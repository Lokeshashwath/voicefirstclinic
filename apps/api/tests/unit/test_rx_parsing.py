"""Deterministic prescription parsing: returns None instead of guessing."""

from __future__ import annotations

import pytest

from app.modules.prescriptions import parsing as p


@pytest.mark.parametrize(
    ("text", "code", "per_day", "as_needed"),
    [
        ("twice daily", "BD", 2, False),
        ("one tab BD", "BD", 2, False),
        ("1-0-1", "1-0-1", 2, False),
        ("1-1-1 after food", "1-1-1", 3, False),
        ("three times a day", "TDS", 3, False),
        ("thrice daily", "TDS", 3, False),
        ("QID", "QID", 4, False),
        ("once daily in the morning", "OD", 1, False),
        ("at bedtime", "HS", 1, False),
        ("every 8 hours", "Q8H", 3, False),
        ("SOS for fever", "SOS", None, True),
        ("as needed", "SOS", None, True),
    ],
)
def test_frequency(text: str, code: str, per_day: float | None, as_needed: bool) -> None:
    f = p.parse_frequency(text)
    assert f is not None and (f.code, f.per_day, f.as_needed) == (code, per_day, as_needed)


@pytest.mark.parametrize("text", [None, "", "take it", "twice daily and once daily"])
def test_frequency_missing_or_conflicting_is_none(text: str | None) -> None:
    assert p.parse_frequency(text) is None


@pytest.mark.parametrize(
    ("text", "value", "unit", "days"),
    [
        ("for three days", 3, "days", 3),
        ("x 5 days", 5, "days", 5),
        ("for 2 weeks", 2, "weeks", 14),
        ("for a month", 1, "months", 30),
        ("continue till review", None, "ongoing", None),
    ],
)
def test_duration(text: str, value: float | None, unit: str, days: float | None) -> None:
    d = p.parse_duration(text)
    assert d is not None and (d.value, d.unit, d.days) == (value, unit, days)


@pytest.mark.parametrize("text", [None, "", "until better", "for 3 days then 5 days"])
def test_duration_missing_or_ambiguous_is_none(text: str | None) -> None:
    assert p.parse_duration(text) is None


@pytest.mark.parametrize(
    ("text", "value", "unit"),
    [("one tablet", 1, "tablet"), ("1 tab", 1, "tablet"), ("half tablet", 0.5, "tablet"),
     ("two puffs", 2, "puff"), ("5 ml", 5, "mL")],
)  # fmt: skip
def test_dose(text: str, value: float, unit: str) -> None:
    d = p.parse_dose(text)
    assert d is not None and (d.value, d.unit) == (value, unit)


@pytest.mark.parametrize(
    ("text", "strength"),
    [("Paracetamol 650 mg", "650 mg"), ("650mg", "650 mg"), ("salbutamol 100 mcg/dose", "100 mcg/dose"),
     ("125 mg/5 ml syrup", "125 mg/5 mL"), ("60000 IU", "60000 IU")],
)  # fmt: skip
def test_strength(text: str, strength: str) -> None:
    assert p.parse_strength(text) == strength


def test_strength_two_values_or_none_is_none() -> None:
    assert p.parse_strength("500 mg or 650 mg") is None
    assert p.parse_strength("paracetamol tablets") is None


def test_unit_missing_number_is_detected() -> None:
    assert p.bare_number_after_name("Paracetamol 650, one tablet twice daily") == "650"
    assert p.bare_number_after_name("Paracetamol 650 mg") is None
    # A later number (here the duration) is not a strength without a unit.
    assert p.bare_number_after_name("Amoxicillin one capsule TDS for 5 days") is None


def test_food_route_quantity() -> None:
    assert p.parse_food_timing("after food") == "after food"
    assert p.parse_food_timing("on an empty stomach") == "before food"
    assert p.parse_food_timing("after food or before food") is None
    assert p.parse_route("apply on the rash") == "topical"
    assert p.quantity(p.Dose(1, "tablet"), p.parse_frequency("BD"), p.parse_duration("3 days")) == 6
    assert p.quantity(p.Dose(1, "tablet"), p.parse_frequency("SOS"), p.parse_duration("3 days")) is None
    assert p.quantity(p.Dose(2, "puff"), p.parse_frequency("BD"), p.parse_duration("3 days")) is None


def test_numbers_mentioned_includes_words() -> None:
    assert p.numbers_mentioned("Paracetamol 650 mg one tablet twice daily for three days") >= {650, 1, 2, 3}
    assert p.numbers_mentioned("ಪ್ಯಾರಸಿಟಮಾಲ್ ೬೫೦") == {650}


@pytest.mark.parametrize(
    ("phrase", "name"),
    [
        ("Prescribe Paracetamol 650 mg, one tablet twice daily after food for three days", "Paracetamol"),
        ("Dolo 650 one tab BD x 3 days after food", "Dolo 650"),
        ("Tab. Amoxicillin 500 mg TDS for 5 days", "Amoxicillin"),
        ("Paracetamol twice daily", "Paracetamol"),
        ("amoxicillin + clavulanic acid 625 mg BD", "amoxicillin + clavulanic acid"),
    ],
)
def test_medicine_name(phrase: str, name: str) -> None:
    assert p.medicine_name_of(phrase) == name


def test_split_items() -> None:
    text = (
        "Paracetamol 650 mg BD for 3 days; Cetirizine 10 mg at bedtime for 5 days\nORS after each loose stool"
    )
    assert len(p.split_items(text)) == 3
