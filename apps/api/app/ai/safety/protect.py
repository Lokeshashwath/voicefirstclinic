"""Keep medicine names out of the translator's hands.

Machine translation transliterates medicine names into the target script, and sometimes gets them wrong
(the Sarvam evaluation turned "Amoxicillin" into a different-sounding name in Hindi). Before translating,
each known medicine name is replaced by a numbered placeholder; afterwards the original spelling is put
back. If the provider damages a placeholder, the unmasked text is translated instead, and the
``drug_name_unverified`` check in ``terms.check_translation`` flags any name that did not survive.

The organization's approved glossary uses the same mechanism (the vendor API takes no glossary): each
approved term in the source text becomes a placeholder, and the placeholder becomes the approved
translation. Medicine names are masked first and always keep their original spelling.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.ai.interfaces.common import LanguageCode
from app.ai.interfaces.text import Glossary, TranslationProvider, TranslationResult
from app.ai.safety.terms import drug_pattern

# Also accepts a placeholder whose word the translator translated, e.g. [औषधम्_1] or [ड्रग_1].
_PLACEHOLDER = re.compile(r"\[\s*(?:DRUG[_ ]?|[^\[\]\s\d]{1,24}_)(\d+)\s*\]", re.IGNORECASE)


@dataclass(frozen=True)
class MaskedText:
    text: str
    names: list[str]  # names[i] replaces [DRUG_{i+1}]


def mask_drug_names(text: str) -> MaskedText:
    names: list[str] = []

    def repl(m: re.Match[str]) -> str:
        name = m.group(1)
        for i, known in enumerate(names):
            if known.lower() == name.lower():
                return f"[DRUG_{i + 1}]"
        names.append(name)
        return f"[DRUG_{len(names)}]"

    return MaskedText(drug_pattern().sub(repl, text), names)


def unmask_drug_names(text: str, names: list[str]) -> str | None:
    """Put the names back. Returns None when a placeholder is missing, unknown or the text has none left."""
    seen: set[int] = set()
    unknown = False

    def repl(m: re.Match[str]) -> str:
        nonlocal unknown
        index = int(m.group(1))
        if not 1 <= index <= len(names):
            unknown = True
            return m.group(0)
        seen.add(index)
        return names[index - 1]

    restored = _PLACEHOLDER.sub(repl, text)
    if unknown or seen != set(range(1, len(names) + 1)):
        return None
    return restored


def _term_pattern(term: str) -> re.Pattern[str]:
    """The term as a whole word in any script: not preceded or followed by a letter, digit or mark.

    ``\\w`` misses Indic vowel signs (combining marks), so the Indic blocks U+0900-U+0DFF count as word
    characters too: "ಜ್ವರ" inside "ಜ್ವರದ" is not a match.
    """
    word = r"\wऀ-෿"
    return re.compile(rf"(?<![{word}]){re.escape(term)}(?![{word}])", re.IGNORECASE)


def mask_glossary(masked: MaskedText, glossary: Glossary | None) -> MaskedText:
    """Mask approved glossary terms (longest first) after the medicine names; numbering continues."""
    if not glossary or not glossary.entries:
        return masked
    text, replacements = masked.text, list(masked.names)
    for entry in sorted(glossary.entries, key=lambda e: len(e.term), reverse=True):
        pattern = _term_pattern(entry.term.strip())
        if not entry.term.strip() or not pattern.search(text):
            continue
        replacements.append(entry.translation)
        text = pattern.sub(f"[DRUG_{len(replacements)}]", text)
    return MaskedText(text, replacements)


def applied_terms(text: str, glossary: Glossary | None) -> list[str]:
    """Glossary terms present in ``text`` (shown to the clinician next to the translation)."""
    if not glossary:
        return []
    return [e.term for e in glossary.entries if e.term.strip() and _term_pattern(e.term.strip()).search(text)]


async def translate_protecting_drugs(
    provider: TranslationProvider,
    text: str,
    source: LanguageCode,
    target: LanguageCode,
    glossary: Glossary | None = None,
) -> TranslationResult:
    masked = mask_glossary(mask_drug_names(text), glossary)
    if not masked.names:
        return await provider.translate(text, source, target, None)
    result = await provider.translate(masked.text, source, target, None)
    restored = unmask_drug_names(result.text, masked.names)
    if restored is None:
        return await provider.translate(text, source, target, None)
    return result.model_copy(update={"text": restored})
