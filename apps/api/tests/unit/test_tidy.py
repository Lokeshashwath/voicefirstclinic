"""Natural speech into clean text: only fillers, stumbles and punctuation may change; checked in code."""

from __future__ import annotations

import pytest

from app.modules.translation.tidy import check, dev_mock_tidy, needs_tidy


@pytest.mark.parametrize(
    ("heard", "clean"),
    [
        ("umm I I have fever since three days", "I have fever since three days."),
        ("Doctor, uh, the the pain is in my chest", "Doctor, the pain is in my chest."),
        ("ಅಂದ್ರೆ ನನಗೆ ನನಗೆ ಜ್ವರ ಇದೆ", "ನನಗೆ ಜ್ವರ ಇದೆ."),
        ("मतलब मुझे मुझे बुखार है", "मुझे बुखार है।"),
        ("you know I take Dolo 650 twice", "I take Dolo 650 twice."),
    ],
)
def test_fillers_and_stumbles_may_go(heard: str, clean: str) -> None:
    assert check(heard, clean) is None


@pytest.mark.parametrize(
    ("heard", "clean", "reason"),
    [
        ("umm I have fever and cough", "I have fever.", "content_removed"),  # a symptom dropped
        ("umm I have fever", "I have high fever.", "words_changed"),  # a word added
        ("umm I have fever", "I have pyrexia.", "words_changed"),  # a word changed
        ("umm ನನಗೆ ಜ್ವರ ಬರುತ್ತೆ", "ನನಗೆ ಜ್ವರ ಬರುತ್ತದೆ", "words_changed"),  # dialect "corrected"
        ("I do not not have pain", "I do not have pain.", "negation_changed"),
        ("umm take take 650 mg 2 2 times", "Take 650 mg 2 times.", "numbers_changed"),
        ("umm umm umm um uh fever", "Fever.", "too_much_removed"),
        ("umm uh", "", "empty"),
    ],
)
def test_anything_else_keeps_the_line_as_heard(heard: str, clean: str, reason: str) -> None:
    assert check(heard, clean) == reason


def test_only_lines_with_fillers_or_repeats_are_sent() -> None:
    assert needs_tidy("umm I have fever")
    assert needs_tidy("I I have fever")
    assert not needs_tidy("I have had fever for three days.")  # already clean: no AI call
    assert not needs_tidy("umm ok")  # too short to matter


def test_development_stand_in_passes_its_own_checks() -> None:
    heard = "umm I I have, uh, fever since ಅಂದ್ರೆ three days"
    clean = dev_mock_tidy(heard)
    assert clean == "I have, fever since three days"
    assert check(heard, clean) is None
