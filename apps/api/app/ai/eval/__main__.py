"""Provider evaluation harness (AI_PROVIDERS.md § 8).

    uv run python -m app.ai.eval mt  --provider sarvam [--targets en,kn,hi]
    uv run python -m app.ai.eval asr --provider sarvam            # TTS -> ASR round trip

MT metrics (no reference needed): numeric fidelity, medicine-name preservation, back-translation chrF,
confidence bands, latency. ASR round trip: a provider TTS voice speaks each synthetic sentence, the
provider ASR transcribes it; character error rate + number/medicine survival. Round-trip ASR is a first
signal only (synthetic voices are easier than patients); real-voice golden sets come next.

Reports (metrics only, no audio) are written to eval-reports/ (git-ignored). Calls real vendors and
costs money when a real provider is selected.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.ai.interfaces import ASRHints, AudioInput, Capability, ProviderError, VoiceSpec
from app.ai.registry import get_provider
from app.ai.safety.protect import translate_protecting_drugs
from app.ai.safety.quality import assess, chrf
from app.ai.safety.terms import check_translation, find_terms, numbers_in

GOLDEN = Path(__file__).with_name("golden_clinical.json")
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


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.ai.eval")
    parser.add_argument("capability", choices=["mt", "asr"])
    parser.add_argument("--provider", default="mock")
    parser.add_argument("--targets", default="en,kn,hi")
    args = parser.parse_args()
    try:
        report = asyncio.run(
            eval_mt(args.provider, args.targets.split(","))
            if args.capability == "mt"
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
