"""Speech-recognition hints for a conversation: most useful first, no duplicates, at most 50."""

from __future__ import annotations

from app.ai.safety.terms import DEFAULT_KEYTERMS
from app.modules.translation.keyterms import MAX_KEYTERMS, merge


def test_patient_terms_come_first_and_duplicates_drop() -> None:
    terms = merge(["Warfarin", "penicillin"], ["Paracetamol"], ["warfarin", "Dolo"], DEFAULT_KEYTERMS)
    assert terms[:3] == ["Warfarin", "penicillin", "Paracetamol"]
    assert [t.lower() for t in terms].count("warfarin") == 1
    assert len(terms) == MAX_KEYTERMS


def test_long_phrases_are_not_hints() -> None:
    assert merge(["take one tablet after food at night"], ["x" * 70], ["Vitamin D"]) == ["Vitamin D"]
