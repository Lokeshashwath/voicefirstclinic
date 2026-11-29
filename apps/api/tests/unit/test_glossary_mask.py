"""Phase 2 follow-up: approved glossary terms are masked through machine translation."""

from __future__ import annotations

from app.ai.interfaces.text import Glossary, GlossaryEntry
from app.ai.safety.protect import applied_terms, mask_drug_names, mask_glossary, unmask_drug_names


def _g(*pairs: tuple[str, str]) -> Glossary:
    return Glossary(entries=[GlossaryEntry(term=t, translation=tr) for t, tr in pairs])


def test_whole_words_longest_first_case_insensitive() -> None:
    g = _g(("throat", "ಗಂಟಲು"), ("sore throat", "ಗಂಟಲು ನೋವು"))
    m = mask_glossary(mask_drug_names("Sore throat since Monday; throat is red"), g)
    assert m.text == "[DRUG_1] since Monday; [DRUG_2] is red"
    assert m.names == ["ಗಂಟಲು ನೋವು", "ಗಂಟಲು"]
    assert unmask_drug_names(m.text, m.names) == "ಗಂಟಲು ನೋವು since Monday; ಗಂಟಲು is red"
    assert mask_glossary(mask_drug_names("throatiness"), g).names == []  # not inside a longer word


def test_indic_word_boundaries_include_vowel_signs() -> None:
    g = _g(("ಜ್ವರ", "fever"))
    assert mask_glossary(mask_drug_names("ಜ್ವರದ ಲಕ್ಷಣ"), g).names == []  # ಜ್ವರ inside ಜ್ವರದ
    assert mask_glossary(mask_drug_names("ನನಗೆ ಜ್ವರ ಇದೆ"), g).text == "ನನಗೆ [DRUG_1] ಇದೆ"


def test_medicine_names_are_masked_first_and_keep_their_spelling() -> None:
    g = _g(("fever", "ಜ್ವರ"))
    m = mask_glossary(mask_drug_names("Paracetamol 650 mg for fever"), g)
    assert m.text == "[DRUG_1] 650 mg for [DRUG_2]"
    assert m.names == ["Paracetamol", "ಜ್ವರ"]
    assert applied_terms("Paracetamol 650 mg for fever", g) == ["fever"]
    assert applied_terms("anything", None) == []
