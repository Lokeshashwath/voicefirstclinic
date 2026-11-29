"""Medical-term safety checks: the cases that matter clinically (synthetic examples)."""

from __future__ import annotations

import pytest

from app.ai.safety.quality import assess, chrf
from app.ai.safety.terms import (
    COMMON_MEDICINES,
    DEFAULT_KEYTERMS,
    DRUG_LEXICON,
    check_translation,
    find_terms,
    medicine_sound_alikes,
    normalize_digits,
    numbers_in,
)


def test_indic_digits_are_normalized() -> None:
    assert normalize_digits("೬೫೦ mg") == "650 mg"
    assert normalize_digits("५०० मिलीग्राम") == "500 मिलीग्राम"


def test_finds_drugs_doses_frequencies_and_numbers() -> None:
    terms = {(t.kind, t.text.lower()) for t in find_terms("Take Paracetamol 650mg BD for 3 days, BP 140/90")}
    assert ("drug", "paracetamol") in terms
    assert ("dose", "650 mg") in terms
    assert ("frequency", "bd") in terms
    assert ("number", "3") in terms
    assert ("number", "140/90") in terms


@pytest.mark.parametrize(
    ("source", "translated", "flagged"),
    [
        ("Paracetamol 650 mg twice daily", "ಪ್ಯಾರಸಿಟಮಾಲ್ 650 mg ದಿನಕ್ಕೆ ಎರಡು ಬಾರಿ", False),
        ("Paracetamol 650 mg twice daily", "ಪ್ಯಾರಸಿಟಮಾಲ್ 65 mg ದಿನಕ್ಕೆ ಎರಡು ಬಾರಿ", True),  # 650 -> 65
        ("Take it for 3 days", "೫ ದಿನಗಳ ಕಾಲ ತೆಗೆದುಕೊಳ್ಳಿ", True),  # 3 -> 5 (Kannada digit)
        ("Take it for 3 days", "೩ ದಿನಗಳ ಕಾಲ ತೆಗೆದುಕೊಳ್ಳಿ", False),  # Kannada 3 is fine
        ("Fever since yesterday", "ನಿನ್ನೆಯಿಂದ 2 ಬಾರಿ ಜ್ವರ", True),  # invented number
        ("Dose 1.5 ml", "ಪ್ರಮಾಣ 1.50 ml", False),  # same value
    ],
)
def test_numeric_fidelity(source: str, translated: str, flagged: bool) -> None:
    report = check_translation(source, translated)
    assert any(w.code == "numeric_mismatch" for w in report.warnings) is flagged
    assert report.has_high is flagged


def test_unverifiable_drug_names_are_flagged_not_guessed() -> None:
    report = check_translation("Start Amoxicillin 500 mg", "ಅಮೋಕ್ಸಿಸಿಲಿನ್ 500 mg ಪ್ರಾರಂಭಿಸಿ")
    codes = {w.code: w for w in report.warnings}
    assert "drug_name_unverified" in codes
    assert codes["drug_name_unverified"].detail == "Amoxicillin"
    assert "numeric_mismatch" not in codes
    kept = check_translation("Start Amoxicillin 500 mg", "Amoxicillin 500 mg ಪ್ರಾರಂಭಿಸಿ")
    assert kept.warnings == []


def test_numbers_counted_as_multiset() -> None:
    assert numbers_in("1-0-1 for 5 days") == numbers_in("1 0 1 5")


def test_chrf_similarity() -> None:
    assert chrf("I have had fever for three days", "I have had fever for three days") == pytest.approx(1.0)
    assert chrf("I have had a fever for three days", "I have had fever for three days") > 0.8
    assert chrf("The weather is nice", "I have had fever for three days") < 0.4


def test_confidence_bands() -> None:
    same = "I have had fever for three days"
    assert assess(source=same, back_translation=same, term_warnings=[]).band == "high"
    assert assess(source=same, back_translation=None, term_warnings=[]).band == "medium"
    divergent = assess(source=same, back_translation="The weather is nice today", term_warnings=[])
    assert divergent.band == "low"
    assert any(w.code == "back_translation_divergent" for w in divergent.warnings)
    numeric = check_translation("650 mg", "65 mg").warnings
    assert assess(source=same, back_translation=same, term_warnings=numeric).band == "low"
    low_lang = assess(source=same, back_translation=same, term_warnings=[], language_confidence=0.4)
    assert low_lang.band == "medium"


# --- medicine-name protection through translation -------------------------------------------

from app.ai.interfaces.common import ProviderMeta  # noqa: E402
from app.ai.interfaces.text import TranslationResult  # noqa: E402
from app.ai.safety.protect import mask_drug_names, translate_protecting_drugs, unmask_drug_names  # noqa: E402


def test_mask_and_unmask_round_trip() -> None:
    masked = mask_drug_names("Stop amoxicillin, start Paracetamol; amoxicillin caused a rash.")
    assert masked.text == "Stop [DRUG_1], start [DRUG_2]; [DRUG_1] caused a rash."
    assert masked.names == ["amoxicillin", "Paracetamol"]
    assert unmask_drug_names("[DRUG_2] ಮತ್ತು [ DRUG_1 ]", masked.names) == "Paracetamol ಮತ್ತು amoxicillin"


def test_unmask_accepts_placeholders_the_translator_translated() -> None:
    assert unmask_drug_names("[औषधम्_1] 500 मि.ग्रा.", ["Metformin"]) == "Metformin 500 मि.ग्रा."
    assert unmask_drug_names("[ड्रग_1] लैओ", ["Amoxicillin"]) == "Amoxicillin लैओ"


def test_unmask_rejects_lost_or_invented_placeholders() -> None:
    assert unmask_drug_names("only [DRUG_1]", ["a", "b"]) is None
    assert unmask_drug_names("[DRUG_1] [DRUG_3]", ["a"]) is None


class _FakeMT:
    def __init__(self, transform: object) -> None:
        self.calls: list[str] = []
        self.transform = transform

    async def translate(self, text: str, source: str, target: str, glossary: object) -> TranslationResult:
        self.calls.append(text)
        out = self.transform(text)  # type: ignore[operator]
        meta = ProviderMeta(provider="fake", model="fake", is_mock=True, latency_ms=0)
        return TranslationResult(meta=meta, text=out, source=source, target=target)


async def test_translation_keeps_the_original_medicine_spelling() -> None:
    mt = _FakeMT(lambda t: t.replace("Take", "ತೆಗೆದುಕೊಳ್ಳಿ"))
    r = await translate_protecting_drugs(mt, "Take Amoxicillin 500 mg", "en", "kn")  # type: ignore[arg-type]
    assert mt.calls == ["Take [DRUG_1] 500 mg"]
    assert r.text == "ತೆಗೆದುಕೊಳ್ಳಿ Amoxicillin 500 mg"


async def test_translation_falls_back_to_plain_text_when_placeholder_is_damaged() -> None:
    mt = _FakeMT(lambda t: t.replace("[DRUG_1]", "DRUG"))
    r = await translate_protecting_drugs(mt, "Take Amoxicillin", "en", "hi")  # type: ignore[arg-type]
    assert mt.calls == ["Take [DRUG_1]", "Take Amoxicillin"]
    assert r.text == "Take Amoxicillin"


def test_digits_are_normalized_in_every_supported_script() -> None:
    from app.ai.safety.terms import normalize_digits

    samples = ["६५०", "৬৫০", "੬੫੦", "૬૫૦", "୬୫୦", "௬௫௦", "౬౫౦", "೬೫೦", "൬൫൦", "٦٥٠", "۶۵۰", "᱖᱕᱐", "꯶꯵꯰"]
    assert [normalize_digits(s) for s in samples] == ["650"] * len(samples)


def test_every_language_has_a_name_voice_and_consent_draft() -> None:
    from app.ai.adapters.sarvam.client import from_sarvam, get_sarvam_settings, to_sarvam
    from app.core.languages import LANGUAGE_CODES, LANGUAGE_NAMES, VOICE_LANGUAGES
    from app.modules.consent.service import CONSENT_NOTICES

    for code in LANGUAGE_CODES:
        assert code in LANGUAGE_NAMES and code in CONSENT_NOTICES
        assert bool(get_sarvam_settings().tts_voices.get(code)) == (code in VOICE_LANGUAGES), code
        assert from_sarvam(to_sarvam(code)) == code
    assert to_sarvam("or") == "od-IN" and from_sarvam("od-IN") == "or"


@pytest.mark.parametrize(
    ("heard", "known"),
    [("Salbutal", "Salbutamol"), ("Amlodipin", "Amlodipine"), ("Pantoprazol", "Pantoprazole")],
)
def test_misheard_medicine_is_flagged_never_changed(heard: str, known: str) -> None:
    assert medicine_sound_alikes(f"Take {heard} as told") == [(heard, known)]


def test_known_medicines_and_ordinary_words_are_not_flagged() -> None:
    text = "Take Paracetamol and Salbutamol, breathe slowly, come back after three weeks with the tablets."
    assert medicine_sound_alikes(text) == []


def test_every_lexicon_medicine_is_ranked_once_for_speech_hints() -> None:
    assert sorted(COMMON_MEDICINES) == sorted(DRUG_LEXICON)
    assert len(DEFAULT_KEYTERMS) == 50 and DEFAULT_KEYTERMS[:3] == ["Dolo", "Paracetamol", "Crocin"]
    assert "Salbutamol" in DEFAULT_KEYTERMS and "Pantoprazole" in DEFAULT_KEYTERMS
