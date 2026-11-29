"""Provider evaluation harness (AI_PROVIDERS.md § 8).

    uv run python -m app.ai.eval mt  --provider sarvam [--targets en,kn,hi]
    uv run python -m app.ai.eval asr --provider sarvam            # TTS -> ASR round trip
    uv run python -m app.ai.eval speech --provider sarvam         # recognition accuracy (golden_speech.json)

MT metrics (no reference needed): numeric fidelity, medicine-name preservation, back-translation chrF,
confidence bands, latency. ASR round trip: a provider TTS voice speaks each synthetic sentence, the
provider ASR transcribes it; character error rate + number/medicine survival. Round-trip ASR is a first
signal only (synthetic voices are easier than patients); real-voice golden sets come next.

Speech accuracy: each line of golden_speech.json (plain and code-mixed Kannada/Hindi, English, medicines,
numbers) is spoken by the provider's voice, recognised with automatic language detection as in a live
conversation, both as is ("quiet") and mixed with synthetic room noise at 12 dB ("noisy"). Word and character
error rates, medicine names and numbers kept, language detected. Synthetic voices are easier than patients:
treat the numbers as an upper bound and a before/after yardstick.

Reports (metrics only, no audio) are written to eval-reports/ (git-ignored). Calls real vendors and
costs money when a real provider is selected.
"""

from __future__ import annotations

import argparse
import array
import asyncio
import io
import json
import math
import random
import re
import statistics
import time
import wave
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.ai.interfaces import ASRHints, AudioInput, Capability, ProviderError, VoiceSpec
from app.ai.registry import get_provider
from app.ai.safety.protect import translate_protecting_drugs
from app.ai.safety.quality import assess, chrf
from app.ai.safety.terms import (
    _NUMBER_WORDS,
    DEFAULT_KEYTERMS,
    DRUG_LEXICON,
    check_translation,
    find_terms,
    normalize_digits,
    numbers_in,
    spoken_numbers,
)

GOLDEN = Path(__file__).with_name("golden_clinical.json")
GOLDEN_SPEECH = Path(__file__).with_name("golden_speech.json")
REPORTS = Path("eval-reports")


def _items() -> list[dict[str, str]]:
    return json.loads(GOLDEN.read_text(encoding="utf-8"))["items"]  # type: ignore[no-any-return]


def _cer(hyp: str, ref: str) -> float:
    a, b = list(ref.replace(" ", "")), list(hyp.replace(" ", ""))
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1] / max(1, len(a))


async def eval_mt(provider_name: str, targets: list[str]) -> dict[str, Any]:
    mt = get_provider(Capability.MT, provider_name)
    rows: list[dict[str, Any]] = []
    for item in _items():
        for target in targets:
            if target == item["lang"]:
                continue
            started = time.perf_counter()
            fwd = await translate_protecting_drugs(mt, item["text"], item["lang"], target)
            latency = (time.perf_counter() - started) * 1000
            back = await translate_protecting_drugs(mt, fwd.text, target, item["lang"])
            terms = check_translation(item["text"], fwd.text)
            conf = assess(source=item["text"], back_translation=back.text, term_warnings=terms.warnings)
            drugs = [t.text for t in terms.protected_terms if t.kind == "drug"]
            rows.append(
                {
                    "id": item["id"],
                    "pair": f"{item['lang']}-{target}",
                    "latency_ms": round(latency),
                    "numeric_ok": not any(w.code == "numeric_mismatch" for w in terms.warnings),
                    "has_numbers": bool(numbers_in(item["text"])),
                    "drugs": len(drugs),
                    "drugs_verbatim": len(drugs)
                    - sum(w.code == "drug_name_unverified" for w in terms.warnings),
                    "back_chrf": conf.score,
                    "band": conf.band,
                    "translation": fwd.text,
                    "back_translation": back.text,
                }
            )
    numeric_rows = [r for r in rows if r["has_numbers"]]
    kept, total = sum(r["drugs_verbatim"] for r in rows), sum(r["drugs"] for r in rows)
    return {
        "capability": "mt",
        "provider": provider_name,
        "items": len(rows),
        "numeric_fidelity": round(sum(r["numeric_ok"] for r in numeric_rows) / max(1, len(numeric_rows)), 3),
        "medicine_names_verbatim": f"{kept}/{total}",
        "mean_back_chrf": round(
            statistics.mean(r["back_chrf"] for r in rows if r["back_chrf"] is not None), 3
        ),
        "bands": {b: sum(r["band"] == b for r in rows) for b in ("high", "medium", "low")},
        "latency_p50_ms": round(statistics.median(r["latency_ms"] for r in rows)),
        "rows": rows,
    }


async def eval_asr_roundtrip(provider_name: str) -> dict[str, Any]:
    tts = get_provider(Capability.TTS, provider_name)
    asr = get_provider(Capability.ASR, provider_name)
    rows = []
    for item in _items():
        speech = await tts.synthesize(item["text"], item["lang"], VoiceSpec(), "wav")
        started = time.perf_counter()
        result = await asr.transcribe(
            AudioInput(data=speech.audio, encoding="wav"),
            item["lang"],
            ASRHints(mock_transcript=item["text"]),
        )
        latency = (time.perf_counter() - started) * 1000
        src_terms = {(t.kind, t.text.lower()) for t in find_terms(item["text"]) if t.kind in ("drug", "dose")}
        hyp_terms = {(t.kind, t.text.lower()) for t in find_terms(result.text) if t.kind in ("drug", "dose")}
        rows.append(
            {
                "id": item["id"],
                "lang": item["lang"],
                "latency_ms": round(latency),
                "cer": round(_cer(result.text, item["text"]), 3),
                "numbers_ok": numbers_in(item["text"]) == numbers_in(result.text),
                "medical_terms_kept": f"{len(src_terms & hyp_terms)}/{len(src_terms)}",
                "chrf": round(chrf(result.text, item["text"]), 3),
                "transcript": result.text,
            }
        )
    by_lang: dict[str, list[float]] = {}
    for r in rows:
        by_lang.setdefault(r["lang"], []).append(r["cer"])
    return {
        "capability": "asr_roundtrip",
        "provider": provider_name,
        "items": len(rows),
        "cer_by_language": {k: round(statistics.mean(v), 3) for k, v in by_lang.items()},
        "numbers_exact": round(sum(r["numbers_ok"] for r in rows) / len(rows), 3),
        "latency_p50_ms": round(statistics.median(r["latency_ms"] for r in rows)),
        "rows": rows,
    }


# --- speech accuracy -----------------------------------------------------------------------------------

# ZWNJ/ZWJ and the Devanagari nukta: the same word, written two ways (ज़्यादा / ज्यादा)
_JOINERS = dict.fromkeys(map(ord, "\u200c\u200d\u093c"), None)
_SAME_WORD = {"milligram": "mg", "milligrams": "mg", "millilitre": "ml", "milliliter": "ml", **_NUMBER_WORDS}
_LATIN = re.compile(r"^[a-z0-9]+$")
_WORD_BREAK = re.compile(r"[\s,.;:!?\"'()\[\]।॥/-]+")  # punctuation only: Indic vowel signs are not \w
# Before 2026-11-29 live turns sent the first 50 medicines alphabetically (Salbutamol, Pantoprazole missing)
ALPHABETICAL_KEYTERMS = sorted(d.title() for d in DRUG_LEXICON if " " not in d)[:50]
SPEECH_RATE = 16_000  # the browser's microphone rate


def _words(text: str) -> list[str]:
    raw = _WORD_BREAK.split(normalize_digits(text.translate(_JOINERS)).lower())
    return [_SAME_WORD.get(w, w) for w in raw if w]


def _wer(hyp: str, ref: str) -> float:
    a, b = _words(ref), _words(hyp)
    prev = list(range(len(b) + 1))
    for i, wa in enumerate(a, 1):
        cur = [i]
        for j, wb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (wa != wb)))
        prev = cur
    return prev[-1] / max(1, len(a))


def _wav_samples(wav_bytes: bytes) -> tuple[list[float], int]:
    with wave.open(io.BytesIO(wav_bytes)) as w:
        if w.getsampwidth() != 2:
            raise ValueError("expected 16-bit speech")
        rate, channels = w.getframerate(), w.getnchannels()
        samples = array.array("h", w.readframes(w.getnframes()))
    return [float(x) for x in samples[::channels]], rate


def _resample(x: list[float], src: int, dst: int) -> list[float]:
    if src == dst or not x:
        return x
    out = []
    for i in range(int(len(x) * dst / src)):
        pos = i * src / dst
        j = int(pos)
        nxt = x[j + 1] if j + 1 < len(x) else x[j]
        out.append(x[j] + (nxt - x[j]) * (pos - j))
    return out


def _power(v: list[float]) -> float:
    return sum(s * s for s in v) / max(1, len(v))


def _with_room_noise(x: list[float], snr_db: float, seed: int) -> list[float]:
    """Fan-like rumble (smoothed noise), mains hum and faint hiss, at the given speech-to-noise ratio."""
    rng = random.Random(seed)  # noqa: S311 - repeatable test noise, not security
    noise, level = [], 0.0
    for i in range(len(x)):
        level = 0.97 * level + 0.03 * rng.gauss(0, 1)
        noise.append(level * 6 + 0.4 * math.sin(2 * math.pi * 50 * i / SPEECH_RATE) + 0.15 * rng.gauss(0, 1))
    scale = math.sqrt(_power(x) / (_power(noise) * 10 ** (snr_db / 10))) if _power(noise) else 0.0
    return [s + n * scale for s, n in zip(x, noise, strict=True)]


def _pcm(x: list[float]) -> bytes:
    return array.array("h", (max(-32768, min(32767, int(s))) for s in x)).tobytes()


def _medicines_kept(item: dict[str, Any], hyp: str, spellings: dict[str, list[str]]) -> tuple[int, int]:
    wanted: list[str] = item.get("medicines", [])
    text = hyp.translate(_JOINERS).lower()
    kept = sum(any(s.translate(_JOINERS).lower() in text for s in spellings.get(m, [m])) for m in wanted)
    return kept, len(wanted)


def _english_kept(item: dict[str, Any], hyp: str) -> tuple[int, int]:
    """English words of a code-mixed line that came back in English letters (the medicine and number checks,
    and the doctor reading the line, rely on them)."""
    if not item.get("mixed"):
        return 0, 0
    english = [w for w in _words(item["text"]) if _LATIN.match(w) and not w.isdigit()]
    said = set(_words(hyp))
    return sum(w in said for w in english), len(english)


def _speech_summary(sel: list[dict[str, Any]]) -> dict[str, Any]:
    wanted = sum(r["medicines_wanted"] for r in sel)
    english = sum(r["english_wanted"] for r in sel)
    return {
        "lines": len(sel),
        "word_error_rate": round(statistics.mean(r["wer"] for r in sel), 3),
        "char_error_rate": round(statistics.mean(r["cer"] for r in sel), 3),
        "language_correct": round(sum(r["language_ok"] for r in sel) / len(sel), 3),
        "numbers_exact": round(sum(r["numbers_ok"] for r in sel) / len(sel), 3),
        "medicines_kept": f"{sum(r['medicines_kept'] for r in sel)}/{wanted}",
        **(
            {"english_in_english_letters": f"{sum(r['english_kept'] for r in sel)}/{english}"}
            if english
            else {}
        ),
    }


async def eval_speech(provider_name: str, *, keyterms: list[str] | None = None) -> dict[str, Any]:
    """Recognition accuracy on golden_speech.json; ``keyterms`` defaults to the list a conversation sends when
    the patient's record and the clinic add nothing (the common-medicines fill)."""
    tts = get_provider(Capability.TTS, provider_name)
    asr = get_provider(Capability.ASR, provider_name)
    golden = json.loads(GOLDEN_SPEECH.read_text(encoding="utf-8"))
    spellings: dict[str, list[str]] = golden["medicine_spellings"]
    phrases = DEFAULT_KEYTERMS if keyterms is None else keyterms
    gate = asyncio.Semaphore(4)

    async def one(index: int, item: dict[str, Any]) -> list[dict[str, Any]]:
        async with gate:
            speech = await tts.synthesize(item["text"], item["lang"], VoiceSpec(), "wav")
            samples, rate = _wav_samples(speech.audio)
            clean = _resample(samples, rate, SPEECH_RATE)
            rows = []
            for condition, sound in (("quiet", clean), ("noisy", _with_room_noise(clean, 12.0, seed=index))):
                audio = AudioInput(data=_pcm(sound), encoding="pcm16", sample_rate_hz=SPEECH_RATE)
                started = time.perf_counter()
                # language detected, as in a live conversation
                result = await asr.transcribe(
                    audio, None, ASRHints(phrases=phrases, mock_transcript=item["text"])
                )
                kept, wanted = _medicines_kept(item, result.text, spellings)
                en_kept, en_wanted = _english_kept(item, result.text)
                # a code-mixed line is right in either script: "fever" or "ಫೀವರ್"
                references = [item["text"], *item.get("also_written", [])]
                rows.append(
                    {
                        "id": item["id"],
                        "lang": item["lang"],
                        "mixed": bool(item.get("mixed")),
                        "condition": condition,
                        "wer": round(min(_wer(result.text, ref) for ref in references), 3),
                        "cer": round(min(_cer(result.text, ref) for ref in references), 3),
                        "language_ok": result.language == item["lang"],
                        "detected": result.language,
                        "numbers_ok": spoken_numbers(item["text"]) == spoken_numbers(result.text),
                        "medicines_kept": kept,
                        "medicines_wanted": wanted,
                        "english_kept": en_kept,
                        "english_wanted": en_wanted,
                        "latency_ms": round((time.perf_counter() - started) * 1000),
                        "transcript": result.text,
                    }
                )
            return rows

    groups = await asyncio.gather(*(one(i, it) for i, it in enumerate(golden["items"])))
    rows = [r for group in groups for r in group]
    summary: dict[str, Any] = {}
    parts: dict[str, Callable[[dict[str, Any]], bool]] = {
        "english": lambda r: r["lang"] == "en",
        "kannada": lambda r: r["lang"] == "kn" and not r["mixed"],
        "hindi": lambda r: r["lang"] == "hi" and not r["mixed"],
        "code_mixed": lambda r: r["mixed"],
    }
    for condition in ("quiet", "noisy"):
        sel = [r for r in rows if r["condition"] == condition]
        summary[condition] = _speech_summary(sel)
        for name, pick in parts.items():
            if part := [r for r in sel if pick(r)]:
                summary[f"{condition}/{name}"] = _speech_summary(part)
    return {
        "capability": "speech",
        "provider": provider_name,
        "golden": golden["version"],
        "keyterms": len(phrases),
        "summary": summary,
        "latency_p50_ms": round(statistics.median(r["latency_ms"] for r in rows)),
        "rows": rows,
    }


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.ai.eval")
    parser.add_argument("capability", choices=["mt", "asr", "speech"])
    parser.add_argument("--provider", default="mock")
    parser.add_argument("--targets", default="en,kn,hi")
    parser.add_argument(
        "--old-keyterms", action="store_true", help="speech: the alphabetical list used before"
    )
    args = parser.parse_args()
    try:
        report = asyncio.run(
            eval_mt(args.provider, args.targets.split(","))
            if args.capability == "mt"
            else eval_speech(args.provider, keyterms=ALPHABETICAL_KEYTERMS if args.old_keyterms else None)
            if args.capability == "speech"
            else eval_asr_roundtrip(args.provider)
        )
    except ProviderError as exc:
        raise SystemExit(
            f"Provider '{exc.provider}' failed ({exc.kind}): {exc}. "
            "For Sarvam, set SARVAM_API_KEY in .env (see .env.example)."
        ) from None
    report["generated_at"] = datetime.now(UTC).isoformat()
    REPORTS.mkdir(exist_ok=True)
    out = REPORTS / f"{args.capability}-{args.provider}-{datetime.now(UTC):%Y%m%dT%H%M%S}.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = {k: v for k, v in report.items() if k != "rows"}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"Full report: {out}")


if __name__ == "__main__":
    main()
