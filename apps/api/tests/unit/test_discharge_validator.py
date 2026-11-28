"""Discharge validator: fabricated dates rejected, unsourced medicines dropped, numbers checked."""

from __future__ import annotations

from datetime import date

from app.modules.discharge.schemas import DischargeExtraction, ExtractedItem, SourceRef
from app.modules.discharge.sources import Source
from app.modules.discharge.validator import allowed_dates_for, dates_in, validate

SOURCES = {
    "E1": Source("E1", SourceRef(type="encounter", id="e", label="Admission"),
                 "Admitted on 12 Mar 2026 10:30. Admission diagnosis: Acute gastroenteritis. Discharged on 15 Mar 2026 11:00."),
    "R1.1": Source("R1.1", SourceRef(type="prescription", id="rx#1", label="Rx"),
                   "paracetamol 650 mg tablet: 1 tablet · BD · after food · 3 days"),
    "D1": Source("D1", SourceRef(type="dictation", id="d", label="Dictation"), "Fever settled on day 3."),
    "C1": Source("C1", SourceRef(type="condition", id="c", label="Condition"), "Type 2 diabetes (active)"),
}  # fmt: skip
ALLOWED = {date(2026, 3, 12), date(2026, 3, 15)}


def run(**sections: list[tuple[str, list[str]]]):  # type: ignore[no-untyped-def]
    extraction = DischargeExtraction(
        **{k: [ExtractedItem(text=t, source_ids=ids) for t, ids in v] for k, v in sections.items()}
    )
    return validate(extraction, SOURCES, ALLOWED)


def test_fabricated_admission_date_is_rejected() -> None:
    out, stats = run(hospital_course=[("Admitted on 10 Mar 2026 with fever.", ["E1"]),
                                      ("Admitted on 12 Mar 2026 with fever.", ["E1", "D1"])])  # fmt: skip
    assert [i.text for i in out["hospital_course"].items] == ["Admitted on 12 Mar 2026 with fever."]
    assert stats.dropped_fabricated_date == 1


def test_discharge_medication_needs_a_prescription_or_dictation_source() -> None:
    out, stats = run(discharge_medications=[
        ("Paracetamol 650 mg tablet, 1 tablet BD for 3 days", ["R1.1"]),   # kept
        ("Amoxicillin 500 mg capsule TDS", ["C1"]),                        # cites a condition only: dropped
        ("Ibuprofen 650 mg tablet BD", ["R1.1"]),  # numbers match, but the name is not in the source: dropped
        ("Ondansetron 4 mg SOS", []),                                      # no source: dropped
    ])  # fmt: skip
    assert [i.text for i in out["discharge_medications"].items] == [
        "Paracetamol 650 mg tablet, 1 tablet BD for 3 days"
    ]
    assert stats.dropped_unsourced == 2 and stats.dropped_medication_unsourced == 1


def test_numbers_must_be_in_the_cited_sources() -> None:
    out, stats = run(
        hospital_course=[("Fever settled on day 5.", ["D1"]), ("Fever settled on day 3.", ["D1"])]
    )
    assert [i.text for i in out["hospital_course"].items] == ["Fever settled on day 3."]
    assert stats.dropped_number_mismatch == 1


def test_diagnosis_sources_are_restricted() -> None:
    out, _ = run(admission_diagnosis=[("Acute gastroenteritis", ["E1"]), ("Dengue fever", ["R1.1"])])
    assert [i.text for i in out["admission_diagnosis"].items] == ["Acute gastroenteritis"]


def test_empty_sections_are_not_documented() -> None:
    out, _ = run()
    assert all(s.status == "not_documented" for s in out.values())


def test_date_parsing() -> None:
    assert dates_in("on 12 Mar 2026 and 2026-03-15 and 15/03/2026") == [
        date(2026, 3, 15), date(2026, 3, 15), date(2026, 3, 12)]  # fmt: skip
    assert dates_in("dose 1-0-1 for 3 days") == []
    assert dates_in("31/02/2026") == [None]  # impossible date counts as fabricated


def test_allowed_dates_are_the_clinics_local_dates() -> None:
    """01:30 IST on 12 Mar is 20:00 UTC on 11 Mar: the date the clinic wrote (12 Mar) must be allowed."""
    from datetime import UTC, datetime

    from app.core.timefmt import fmt, zone

    ist = zone("Asia/Kolkata")
    admitted = datetime(2026, 3, 11, 20, 0, tzinfo=UTC)
    assert allowed_dates_for(admitted, None, ist) == {date(2026, 3, 12)}
    assert fmt(admitted, ist) == "12 Mar 2026 01:30 IST"
