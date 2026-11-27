"""Medical-term safety checks: the cases that matter clinically (synthetic examples)."""

from __future__ import annotations

import pytest

from app.ai.safety.quality import assess, chrf
from app.ai.safety.terms import check_translation, find_terms, normalize_digits, numbers_in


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
