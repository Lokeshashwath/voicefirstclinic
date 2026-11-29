"""Medical-term detection and fidelity checks around machine translation (AI_PROVIDERS.md § 6).

Vendor-independent: runs on (source, translation) pairs whichever MT provider produced them.
The rule is "never guess": anything that cannot be verified becomes a visible warning.
"""

from __future__ import annotations

import difflib
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Literal

Severity = Literal["high", "medium", "low"]

# --- digits ---------------------------------------------------------------------------------------

# Zero digit of each Indic script we support; the nine digits follow it in Unicode.
_ZEROS = {
    "Devanagari": 0x0966,
    "Bengali": 0x09E6,
    "Gurmukhi": 0x0A66,
    "Gujarati": 0x0AE6,
    "Odia": 0x0B66,
    "Tamil": 0x0BE6,
    "Telugu": 0x0C66,
    "Kannada": 0x0CE6,
    "Malayalam": 0x0D66,
    "Arabic-Indic": 0x0660,
    "Extended Arabic-Indic (Urdu, Kashmiri)": 0x06F0,
    "Ol Chiki (Santali)": 0x1C50,
    "Meetei Mayek (Manipuri)": 0xABF0,
}
_DIGIT_MAP = {zero + i: str(i) for zero in _ZEROS.values() for i in range(10)}


def normalize_digits(text: str) -> str:
    return text.translate(_DIGIT_MAP)


_NUMBER = re.compile(r"(?<![\w.])\d+(?:[.,]\d+)?(?:/\d+)?(?![\w.]*\d)")
_UNIT = r"(?:mg|mcg|µg|ug|g|kg|ml|mL|l|IU|units?|%|mmHg|bpm|drops?|puffs?)"
_DOSE = re.compile(rf"(?<![\w.])(\d+(?:\.\d+)?)\s?({_UNIT})(?![a-zA-Z])", re.IGNORECASE)
_FREQ = re.compile(r"\b(?:OD|BD|BID|TDS|TID|QID|QDS|HS|SOS|PRN|STAT)\b|\b\d-\d-\d(?:-\d)?\b")

# Seed lexicon for Phase 2 (synthetic/dev). Phase 4 replaces this with the medicine catalogue.
DRUG_LEXICON: frozenset[str] = frozenset(
    {
        "paracetamol",
        "acetaminophen",
        "ibuprofen",
        "diclofenac",
        "aceclofenac",
        "aspirin",
        "naproxen",
        "tramadol",
        "amoxicillin",
        "amoxiclav",
        "azithromycin",
        "ciprofloxacin",
        "levofloxacin",
        "ofloxacin",
        "cefixime",
        "cefuroxime",
        "ceftriaxone",
        "doxycycline",
        "metronidazole",
        "nitrofurantoin",
        "metformin",
        "glimepiride",
        "gliclazide",
        "sitagliptin",
        "insulin",
        "amlodipine",
        "telmisartan",
        "losartan",
        "enalapril",
        "ramipril",
        "atenolol",
        "metoprolol",
        "hydrochlorothiazide",
        "furosemide",
        "spironolactone",
        "atorvastatin",
        "rosuvastatin",
        "clopidogrel",
        "warfarin",
        "heparin",
        "pantoprazole",
        "omeprazole",
        "rabeprazole",
        "esomeprazole",
        "ranitidine",
        "famotidine",
        "ondansetron",
        "domperidone",
        "metoclopramide",
        "loperamide",
        "cetirizine",
        "levocetirizine",
        "fexofenadine",
        "montelukast",
        "salbutamol",
        "levosalbutamol",
        "budesonide",
        "prednisolone",
        "dexamethasone",
        "hydrocortisone",
        "levothyroxine",
        "thyroxine",
        "folic acid",
        "iron",
        "calcium",
        "vitamin d",
        "ors",
        "zinc",
        "albendazole",
        "ivermectin",
        "fluconazole",
        "clotrimazole",
        "acyclovir",
        "oseltamivir",
        "chloroquine",
        "hydroxychloroquine",
        "artemether",
        "lumefantrine",
        "dolo",
        "crocin",
        "calpol",
        "combiflam",
    }
)


# The same medicines, most common in Indian outpatient practice first (a judgement, for speech-recognition
# hints when a clinic has no prescribing history yet). Every DRUG_LEXICON name appears once (tested).
COMMON_MEDICINES: tuple[str, ...] = (
    "dolo", "paracetamol", "crocin", "calpol", "combiflam", "pantoprazole", "amoxicillin", "azithromycin",
    "cetirizine", "metformin", "amlodipine", "telmisartan", "atorvastatin", "ondansetron", "domperidone",
    "omeprazole", "rabeprazole", "ibuprofen", "diclofenac", "aceclofenac", "amoxiclav", "cefixime",
    "ciprofloxacin", "levocetirizine", "montelukast", "salbutamol", "levosalbutamol", "budesonide",
    "prednisolone", "dexamethasone", "thyroxine", "levothyroxine", "glimepiride", "gliclazide", "sitagliptin",
    "insulin", "losartan", "atenolol", "metoprolol", "ramipril", "enalapril", "rosuvastatin", "clopidogrel",
    "aspirin", "metronidazole", "doxycycline", "ofloxacin", "levofloxacin", "ors", "albendazole",
    "cefuroxime", "ceftriaxone", "nitrofurantoin", "ivermectin", "fluconazole", "clotrimazole", "acyclovir",
    "oseltamivir", "famotidine", "ranitidine", "esomeprazole", "metoclopramide", "loperamide", "fexofenadine",
    "tramadol", "naproxen", "hydrochlorothiazide", "furosemide", "spironolactone", "warfarin", "heparin",
    "hydrocortisone", "folic acid", "vitamin d", "calcium", "iron", "zinc", "chloroquine",
    "hydroxychloroquine", "artemether", "lumefantrine", "acetaminophen",
)  # fmt: skip


# Speech-recognition hints when the patient's record and the clinic add nothing (keyterms.py)
DEFAULT_KEYTERMS: list[str] = [
    m.upper() if len(m) <= 3 else m[:1].upper() + m[1:] for m in COMMON_MEDICINES[:50]
]


def _compile(names: frozenset[str]) -> re.Pattern[str]:
    alternatives = "|".join(sorted((re.escape(d) for d in names), key=len, reverse=True))
    return re.compile(r"\b(" + alternatives + r")\b", re.IGNORECASE)


DRUG_PATTERN = _compile(DRUG_LEXICON)


def extend_drug_lexicon(names: set[str]) -> int:
    """Match these medicine names (e.g. the catalogue's) in addition to the seed lexicon.

    Called at startup. Returns the lexicon size. Read the pattern through ``drug_pattern()``, never by
    importing ``DRUG_PATTERN`` directly (an import binds the old pattern).
    """
    global DRUG_PATTERN
    combined = DRUG_LEXICON | frozenset(n.lower() for n in names if len(n.strip()) >= 3)
    DRUG_PATTERN = _compile(combined)
    return len(combined)


def drug_pattern() -> re.Pattern[str]:
    return DRUG_PATTERN


@dataclass(frozen=True)
class ProtectedTerm:
    kind: Literal["number", "dose", "drug", "frequency"]
    text: str


@dataclass(frozen=True)
class Warning:
    code: str
    severity: Severity
    message: str
    detail: str | None = None

    def as_dict(self) -> dict[str, str | None]:
        return {"code": self.code, "severity": self.severity, "message": self.message, "detail": self.detail}


@dataclass
class TermReport:
    protected_terms: list[ProtectedTerm] = field(default_factory=list)
    warnings: list[Warning] = field(default_factory=list)

    @property
    def has_high(self) -> bool:
        return any(w.severity == "high" for w in self.warnings)


def numbers_in(text: str) -> Counter[str]:
    normalized = normalize_digits(text).replace(",", "")
    return Counter(n.rstrip("0").rstrip(".") if "." in n else n for n in _NUMBER.findall(normalized))


# Spoken number words (English, Hindi, Kannada), 0-20 and the tens. People say "three days"/"ಮೂರು ದಿನ";
# a note written from it says "3 days". Only used on the SOURCE side of a check, so a number still has to
# have been said to be accepted.
_ENGLISH_0_20 = [
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
    "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen",
    "twenty",
]  # fmt: skip
_HINDI_0_10 = ["शून्य", "एक", "दो", "तीन", "चार", "पांच", "छह", "सात", "आठ", "नौ", "दस"]
_KANNADA_0_10 = [
    "ಸೊನ್ನೆ", "ಒಂದು", "ಎರಡು", "ಮೂರು", "ನಾಲ್ಕು", "ಐದು", "ಆರು", "ಏಳು", "ಎಂಟು", "ಒಂಬತ್ತು", "ಹತ್ತು",
]  # fmt: skip
_NUMBER_WORDS: dict[str, str] = {
    **{w: str(i) for words in (_ENGLISH_0_20, _HINDI_0_10, _KANNADA_0_10) for i, w in enumerate(words)},
    "thirty": "30", "forty": "40", "fifty": "50", "sixty": "60", "seventy": "70", "eighty": "80",
    "ninety": "90", "hundred": "100",
    "पाँच": "5", "छः": "6", "ग्यारह": "11", "बारह": "12", "पंद्रह": "15", "बीस": "20", "तीस": "30",
    "ಹನ್ನೆರಡು": "12", "ಹದಿನೈದು": "15", "ಇಪ್ಪತ್ತು": "20", "ಮೂವತ್ತು": "30",
}  # fmt: skip
# Split on spaces and punctuation: Indic vowel signs are not regex "word" characters, so \w would cut words.
_SEPARATORS = re.compile(r"[\s,.;:!?()\[\]\"'।॥-]+")


def spoken_numbers(text: str) -> Counter[str]:
    """Numbers in the text, written as digits or said as words ("three", "तीन", "ಮೂರು" all count as 3)."""
    found = numbers_in(text)
    for word in _SEPARATORS.split(text.lower()):
        if word in _NUMBER_WORDS:
            found[_NUMBER_WORDS[word]] += 1
    return found


def find_terms(text: str) -> list[ProtectedTerm]:
    normalized = normalize_digits(text)
    terms: list[ProtectedTerm] = []
    seen: set[tuple[str, str]] = set()

    def add(kind: Literal["number", "dose", "drug", "frequency"], value: str) -> None:
        key = (kind, value.lower())
        if key not in seen:
            seen.add(key)
            terms.append(ProtectedTerm(kind, value))

    for m in DRUG_PATTERN.finditer(normalized):
        add("drug", m.group(1))
    for m in _DOSE.finditer(normalized):
        add("dose", f"{m.group(1)} {m.group(2)}")
    for m in _FREQ.finditer(normalized):
        add("frequency", m.group(0))
    dose_numbers = {t.text.split()[0] for t in terms if t.kind == "dose"}
    for n in numbers_in(normalized):
        if n not in dose_numbers:
            add("number", n)
    return terms


def check_translation(source: str, translated: str) -> TermReport:
    """Verify medically significant tokens survived translation."""
    report = TermReport(protected_terms=find_terms(source))

    src_numbers, tgt_numbers = numbers_in(source), numbers_in(translated)
    missing = src_numbers - tgt_numbers
    extra = tgt_numbers - src_numbers
    if missing or extra:
        parts = []
        if missing:
            parts.append("missing " + ", ".join(sorted(missing.elements())))
        if extra:
            parts.append("added " + ", ".join(sorted(extra.elements())))
        report.warnings.append(
            Warning(
                "numeric_mismatch",
                "high",
                "Numbers differ between the original and the translation. "
                "Confirm doses and values before relying on it.",
                "; ".join(parts),
            )
        )

    drugs = [t.text for t in report.protected_terms if t.kind == "drug"]
    unverified = [d for d in drugs if d.lower() not in normalize_digits(translated).lower()]
    if unverified:
        report.warnings.append(
            Warning(
                "drug_name_unverified",
                "medium",
                "Medicine names could not be verified in the translation. Check them in the original text.",
                ", ".join(unverified),
            )
        )
    return report


# --- medicine names that were probably misheard ----------------------------------------------------------

_LATIN_WORD = re.compile(r"[A-Za-z]{5,}")
_SINGLE_WORD_DRUGS: tuple[str, ...] = tuple(sorted(d for d in DRUG_LEXICON if " " not in d))
SOUND_ALIKE_RATIO = 0.8


def medicine_sound_alikes(text: str) -> list[tuple[str, str]]:
    """(heard, known) pairs: a word that is close to a known medicine name without being it ("Salbutal" ->
    "Salbutamol"). For the doctor to confirm; the transcript is never changed. Same first letter, five or more
    letters, similarity >= 0.8; words that are themselves known medicines are skipped."""
    found: list[tuple[str, str]] = []
    seen: set[str] = set()
    for word in _LATIN_WORD.findall(text):
        key = word.lower()
        if key in DRUG_LEXICON or key in seen:
            continue
        seen.add(key)
        best, best_ratio = "", 0.0
        for drug in _SINGLE_WORD_DRUGS:
            if drug[0] != key[0]:
                continue
            ratio = difflib.SequenceMatcher(None, key, drug).ratio()
            if ratio > best_ratio:
                best, best_ratio = drug, ratio
        if best and best_ratio >= SOUND_ALIKE_RATIO:
            found.append((word, best[:1].upper() + best[1:]))
    return found
