"""The scribe post-validator enforces clinical safety rules in code (docs/CLINICAL_SAFETY.md rules 1, 4, 9)."""

from __future__ import annotations

from typing import Any

from app.modules.scribe.schemas import SECTION_KEYS, ScribeExtraction
from app.modules.scribe.validator import Segment, validate

SEGMENTS = [
    Segment("s1", "patient", ("ನನಗೆ ಮೂರು ದಿನದಿಂದ ಜ್ವರ ಇದೆ", "ನನಗೆ ಮೂರು ದಿನದಿಂದ ಜ್ವರ ಇದೆ", "I have had fever for 3 days")),
    Segment("s2", "doctor", ("Temperature is 101 F. Throat looks red.",) * 2),
    Segment("s3", "doctor", ("This looks like viral pharyngitis. Take Paracetamol 650 mg if fever.",) * 2),
    Segment("s4", "patient", ("I think I have typhoid",) * 2),
]


def _run(items: list[dict[str, Any]], suggestions: list[dict[str, Any]] | None = None, **kw: Any):  # type: ignore[no-untyped-def]
    extraction = ScribeExtraction.model_validate({"items": items, "suggestions": suggestions or []})
    return validate(extraction, SEGMENTS, **kw)


def test_sourced_items_are_kept_with_provenance() -> None:
    draft, stats = _run(
        [
            {
                "section": "chief_complaints",
                "text": "Fever for 3 days",
                "provenance": "patient_reported",
                "source_segment_ids": ["s1"],
            },
            {
                "section": "vitals",
                "text": "Temperature 101 F",
                "provenance": "doctor_observed",
                "source_segment_ids": ["s2"],
            },
            {
                "section": "diagnosis",
                "text": "Viral pharyngitis",
                "provenance": "doctor_confirmed",
                "source_segment_ids": ["s3"],
            },
        ]
    )
    assert stats.kept == 3
    assert draft.sections["vitals"].items[0].provenance == "doctor_observed"
    assert draft.sections["diagnosis"].items[0].source_segment_ids == ["s3"]
    assert draft.sections["diagnosis"].status == "documented"


def test_unsourced_or_fabricated_items_are_dropped() -> None:
    draft, stats = _run(
        [
            {
                "section": "past_medical_history",
                "text": "Diabetes for 10 years",
                "provenance": "patient_reported",
                "source_segment_ids": [],
            },
            {
                "section": "medication_history",
                "text": "On Metformin",
                "provenance": "patient_reported",
                "source_segment_ids": ["s99"],
            },
        ]
    )
    assert stats.dropped_unsourced == 2
    assert draft.sections["past_medical_history"].status == "not_documented"
    assert draft.sections["medication_history"].items == []


def test_numbers_not_in_the_cited_speech_are_dropped() -> None:
    _draft, stats = _run(
        [
            {
                "section": "vitals",
                "text": "Temperature 103 F",
                "provenance": "doctor_observed",
                "source_segment_ids": ["s2"],
            },
            {
                "section": "treatment_plan",
                "text": "Paracetamol 500 mg",
                "provenance": "doctor_confirmed",
                "source_segment_ids": ["s3"],
            },
            {
                "section": "chief_complaints",
                "text": "Fever for 3 days",
                "provenance": "patient_reported",
                "source_segment_ids": ["s1"],
            },  # 3 is present in the translation of s1
        ]
    )
    assert stats.dropped_number_mismatch == 2
    assert stats.kept == 1


def test_doctor_provenance_claimed_from_patient_speech_is_downgraded() -> None:
    draft, stats = _run(
        [
            {
                "section": "review_of_systems",
                "text": "Fever",
                "provenance": "doctor_observed",
                "source_segment_ids": ["s1"],
            }
        ]
    )
    assert stats.downgraded_provenance == 1
    assert draft.sections["review_of_systems"].items[0].provenance == "patient_reported"


def test_ai_never_diagnoses_patient_guess_becomes_suggestion() -> None:
    draft, stats = _run(
        [
            {
                "section": "diagnosis",
                "text": "Typhoid fever",
                "provenance": "doctor_confirmed",
                "source_segment_ids": ["s4"],
            },  # the patient said it, not the doctor
            {
                "section": "assessment",
                "text": "Likely viral",
                "provenance": "patient_reported",
                "source_segment_ids": ["s3"],
            },
        ]
    )
    assert stats.moved_to_suggestions == 2
    assert draft.sections["diagnosis"].items == [] and draft.sections["assessment"].items == []
    assert {s.text for s in draft.ai_suggestions} == {"Typhoid fever", "Likely viral"}
    assert all(s.state == "pending" for s in draft.ai_suggestions)


def test_every_section_present_and_marked() -> None:
    draft, _ = _run([])
    assert list(draft.sections) == SECTION_KEYS
    assert all(s.status == "not_documented" for s in draft.sections.values())


def test_section_regeneration_only_touches_that_section() -> None:
    draft, stats = _run(
        [
            {
                "section": "vitals",
                "text": "Temperature 101 F",
                "provenance": "doctor_observed",
                "source_segment_ids": ["s2"],
            },
            {
                "section": "chief_complaints",
                "text": "Fever",
                "provenance": "patient_reported",
                "source_segment_ids": ["s1"],
            },
        ],
        only_section="vitals",
    )
    assert stats.kept == 1
    assert draft.sections["chief_complaints"].items == []


def test_suggestions_citing_unknown_segments_are_dropped() -> None:
    draft, stats = _run(
        [],
        suggestions=[
            {
                "section": "investigations",
                "text": "Consider throat swab",
                "rationale": "Red throat",
                "source_segment_ids": ["s2"],
            },
            {
                "section": "investigations",
                "text": "Order MRI",
                "rationale": "x",
                "source_segment_ids": ["nope"],
            },
        ],
    )
    assert [s.text for s in draft.ai_suggestions] == ["Consider throat swab"]
    assert stats.suggestions_dropped_unsourced == 1


def test_a_number_said_as_a_word_supports_the_digit_in_the_note() -> None:
    """Patients say "three days" / "ಮೂರು ದಿನ" / "तीन दिन"; the note says "3 days". Still never a number nobody said."""
    spoken = [
        Segment("w1", "patient", ("ನನಗೆ ಮೂರು ದಿನಗಳಿಂದ ಜ್ವರ ಇದೆ", "I have had fever for three days")),
        Segment("w2", "patient", ("मुझे तीन दिन से खांसी है", "मुझे तीन दिन से खांसी है")),
    ]
    extraction = ScribeExtraction.model_validate(
        {
            "items": [
                {"section": "chief_complaints", "text": "Fever for 3 days", "provenance": "patient_reported",
                 "source_segment_ids": ["w1"]},
                {"section": "history_of_present_illness", "text": "Cough for 3 days",
                 "provenance": "patient_reported", "source_segment_ids": ["w2"]},
                {"section": "history_of_present_illness", "text": "Fever for 5 days",
                 "provenance": "patient_reported", "source_segment_ids": ["w1"]},
            ],
            "suggestions": [],
        }
    )  # fmt: skip
    draft, stats = validate(extraction, spoken)
    kept = [i.text for s in draft.sections.values() for i in s.items]
    assert "Fever for 3 days" in kept and "Cough for 3 days" in kept
    assert "Fever for 5 days" not in kept and stats.dropped_number_mismatch == 1
