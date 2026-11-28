"""Deterministic prescription parsing. Pure functions; no guessing.

Each parser returns None when the text does not say the thing clearly. The caller turns None into a
clarification; it never substitutes a default (CLINICAL_SAFETY.md rule 7).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from app.ai.safety.terms import normalize_digits

NUMBER_WORDS = {
    "half": 0.5,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "fourteen": 14,
    "fifteen": 15,
    "twenty": 20,
    "thirty": 30,
}
_NUM = r"(\d+(?:\.\d+)?|\d+/\d+|" + "|".join(NUMBER_WORDS) + r"|a|an)"


def to_number(token: str) -> float | None:
    t = token.strip().lower()
    if t in ("a", "an"):
        return 1.0
    if t in NUMBER_WORDS:
        return float(NUMBER_WORDS[t])
    if re.fullmatch(r"\d+/\d+", t):
        num, den = t.split("/")
        return float(num) / float(den) if float(den) else None
    try:
        return float(t)
    except ValueError:
        return None


def numbers_mentioned(text: str) -> set[float]:
    """Every number the text states, as digits or words ("three" -> 3.0, "twice" -> 2.0)."""
    t = normalize_digits(text).lower()
    found = {float(n) for n in re.findall(r"\d+(?:\.\d+)?", t.replace(",", ""))}
    for word, value in NUMBER_WORDS.items():
        if re.search(rf"\b{word}\b", t):
            found.add(float(value))
    for word, value in (("once", 1), ("twice", 2), ("thrice", 3)):
        if re.search(rf"\b{word}\b", t):
            found.add(float(value))
    return found


# --- frequency ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Frequency:
    code: str  # OD, BD, TDS, QID, HS, SOS, STAT, Q<n>H, or the dose pattern e.g. "1-0-1"
    per_day: float | None  # None for as-needed (SOS) and one-off (STAT)
    as_needed: bool = False
    words: str = ""  # the doctor's words that stated it, e.g. "twice daily"


_FREQ_RULES: list[tuple[str, Frequency]] = [
    (
        r"\b(sos|prn|as needed|as required|when required|if needed|when needed)\b",
        Frequency("SOS", None, True),
    ),
    (r"\bstat\b|\bimmediately\b|\bsingle dose\b|\bone time only\b", Frequency("STAT", None)),
    (r"\b(qid|qds|four times (a|per) day|four times daily)\b", Frequency("QID", 4)),
    (
        r"\b(tds|tid|thrice (a |per )?day|thrice daily|three times (a|per) day|three times daily)\b",
        Frequency("TDS", 3),
    ),
    (
        r"\b(bd|bid|twice (a |per )?day|twice daily|two times (a|per) day|two times daily)\b",
        Frequency("BD", 2),
    ),
    (r"\b(hs|at bedtime|at night|bedtime)\b", Frequency("HS", 1)),
    (
        r"\b(od|once (a |per )?day|once daily|daily|every day|every morning|in the morning)\b",
        Frequency("OD", 1),
    ),
]
_DOSE_PATTERN = re.compile(
    r"\b(\d(?:\.\d)?)\s*-\s*(\d(?:\.\d)?)\s*-\s*(\d(?:\.\d)?)(?:\s*-\s*(\d(?:\.\d)?))?\b"
)
_EVERY_HOURS = re.compile(r"\b(?:every|q)\s*(\d{1,2})\s*(?:h|hr|hrs|hours?)\b")


def find_frequencies(text: str) -> list[Frequency]:
    """All frequency statements in the text (more than one distinct code means conflicting instructions)."""
    original = normalize_digits(text)
    t = original.lower() if len(original.lower()) == len(original) else original
    # spans in t index the doctor's original wording (lower() keeps lengths for these scripts)
    found: list[Frequency] = []

    def consume(m: re.Match[str]) -> str:
        # Blank out what matched so a shorter rule cannot match inside it ("daily" in "twice daily").
        return " " * len(m.group(0))

    for m in _DOSE_PATTERN.finditer(t):
        parts = [float(p) for p in m.groups() if p is not None]
        code = m.group(0).replace(" ", "")
        found.append(Frequency(code, sum(parts) if sum(parts) else None, words=code))
    t = _DOSE_PATTERN.sub(consume, t)
    for m in _EVERY_HOURS.finditer(t):
        hours = int(m.group(1))
        if 1 <= hours <= 24 and 24 % hours == 0:
            found.append(Frequency(f"Q{hours}H", 24 / hours, words=original[m.start() : m.end()].strip()))
    t = _EVERY_HOURS.sub(consume, t)
    for pattern, freq in _FREQ_RULES:  # most specific first
        match = re.search(pattern, t)
        if match:
            found.append(
                Frequency(
                    freq.code,
                    freq.per_day,
                    freq.as_needed,
                    words=original[match.start() : match.end()].strip(),
                )
            )
            t = re.sub(pattern, consume, t)
    unique: dict[str, Frequency] = {}
    for f in found:
        unique.setdefault(f.code, f)
    return list(unique.values())


def parse_frequency(text: str | None) -> Frequency | None:
    if not text:
        return None
    found = find_frequencies(text)
    if len(found) != 1:
        return None  # nothing, or more than one: never pick
    return found[0]


# --- duration -------------------------------------------------------------------------------------

# Doctors also write the multiplication sign for "x 3 days" (named regex escape keeps the file ASCII).
_DURATION_LEAD = r"(?:for|x|\N{MULTIPLICATION SIGN}|times)?"
_DURATION = re.compile(rf"\b{_DURATION_LEAD}\s*{_NUM}\s*(day|days|week|weeks|month|months)\b")
_ONGOING = re.compile(
    r"\b(continue|ongoing|long[- ]term|till (next )?review|until (next )?review|lifelong)\b"
)


@dataclass(frozen=True)
class Duration:
    value: float | None  # None when ongoing
    unit: str  # days | weeks | months | ongoing

    @property
    def days(self) -> float | None:
        if self.value is None:
            return None
        return self.value * {"days": 1, "weeks": 7, "months": 30}[self.unit]


def parse_duration(text: str | None) -> Duration | None:
    if not text:
        return None
    t = normalize_digits(text).lower()
    matches = list(_DURATION.finditer(t))
    if len(matches) == 1:
        value = to_number(matches[0].group(1))
        unit = matches[0].group(2)
        if value is None or value <= 0:
            return None
        return Duration(value, unit if unit.endswith("s") else unit + "s")
    if not matches and _ONGOING.search(t):
        return Duration(None, "ongoing")
    return None


# --- dose (amount per administration) ------------------------------------------------------------

DOSE_UNITS = {
    "tablet": "tablet",
    "tablets": "tablet",
    "tab": "tablet",
    "tabs": "tablet",
    "capsule": "capsule",
    "capsules": "capsule",
    "cap": "capsule",
    "caps": "capsule",
    "puff": "puff",
    "puffs": "puff",
    "drop": "drop",
    "drops": "drop",
    "ml": "mL",
    "sachet": "sachet",
    "sachets": "sachet",
    "teaspoon": "teaspoon",
    "teaspoons": "teaspoon",
}
_DOSE = re.compile(rf"\b{_NUM}\s*({'|'.join(sorted(DOSE_UNITS, key=len, reverse=True))})\b")
SOLID_UNITS = {"tablet", "capsule", "sachet"}


@dataclass(frozen=True)
class Dose:
    value: float
    unit: str


def parse_dose(text: str | None) -> Dose | None:
    if not text:
        return None
    t = normalize_digits(text).lower()
    matches = list(_DOSE.finditer(t))
    if len(matches) != 1:
        return None
    value = to_number(matches[0].group(1))
    if value is None or value <= 0:
        return None
    return Dose(value, DOSE_UNITS[matches[0].group(2)])


# --- strength ------------------------------------------------------------------------------------

STRENGTH_UNITS = ("mg", "mcg", "µg", "g", "ml", "iu", "%", "units")
_STRENGTH = re.compile(
    r"\b(\d+(?:\.\d+)?)\s*(mg|mcg|µg|ug|g|gm|ml|iu|%|units?)(?=\W|$)(?:\s*/\s*(\d+(?:\.\d+)?)?\s*(ml|dose))?",
    re.IGNORECASE,
)


def parse_strength(text: str | None) -> str | None:
    """Canonical strength text ("650 mg", "125 mg/5 mL") when exactly one strength is stated."""
    if not text:
        return None
    matches = list(_STRENGTH.finditer(normalize_digits(text)))
    if len(matches) != 1:
        return None
    value, unit, per_value, per_unit = matches[0].groups()
    unit = {"ug": "mcg", "µg": "mcg", "gm": "g", "unit": "units", "ml": "mL", "iu": "IU"}.get(
        unit.lower(), unit.lower()
    )
    value = _clean_number(value)
    if per_unit:
        per = f"{_clean_number(per_value)} " if per_value else ""
        return f"{value} {unit}/{per}{'mL' if per_unit.lower() == 'ml' else per_unit.lower()}"
    return f"{value} {unit}"


def bare_number_after_name(text: str) -> str | None:
    """A number stated right after the medicine name with no unit ("Paracetamol 650, one tablet").

    Only the words of the name itself may come before it: in "Amoxicillin one capsule TDS for 5 days" the
    5 belongs to the duration, not to the name.
    """
    tokens = [t.strip(",.").lower() for t in _LEAD.sub("", text).split()]
    for i, token in enumerate(tokens):
        if re.fullmatch(r"\d+(?:\.\d+)?", token):
            if i == 0:
                return None
            following = tokens[i + 1] if i + 1 < len(tokens) else ""
            if re.match(r"(mg|mcg|µg|ug|g|gm|ml|iu|%|units?)\b", following) or following.startswith("-"):
                return None
            return token
        word_like_name = re.fullmatch(r"[^\W\d_][\w+\-]*|\+", token) is not None
        if not word_like_name or token in NUMBER_WORDS or token in DOSE_UNITS or token in _NAME_STOPWORDS:
            return None
        if find_frequencies(token):
            return None
    return None


def _clean_number(value: str) -> str:
    f = float(value)
    return str(int(f)) if f.is_integer() else value


# --- food timing and route -----------------------------------------------------------------------

_FOOD = [
    (r"\b(after (food|meals?|eating|breakfast|lunch|dinner))\b", "after food"),
    (r"\b(before (food|meals?|eating|breakfast|lunch|dinner)|empty stomach)\b", "before food"),
    (r"\b(with (food|meals?))\b", "with food"),
]
ROUTES = {
    "oral": "oral",
    "orally": "oral",
    "by mouth": "oral",
    "topical": "topical",
    "apply": "topical",
    "inhale": "inhalation",
    "inhaled": "inhalation",
    "inhalation": "inhalation",
    "iv": "intravenous",
    "intravenous": "intravenous",
    "im": "intramuscular",
    "intramuscular": "intramuscular",
    "subcutaneous": "subcutaneous",
    "sublingual": "sublingual",
    "eye drops": "ophthalmic",
    "ear drops": "otic",
}


def parse_food_timing(text: str | None) -> str | None:
    if not text:
        return None
    t = text.lower()
    found = {label for pattern, label in _FOOD if re.search(pattern, t)}
    return found.pop() if len(found) == 1 else None


def parse_route(text: str | None) -> str | None:
    if not text:
        return None
    t = text.lower()
    found = {route for word, route in ROUTES.items() if re.search(rf"\b{re.escape(word)}\b", t)}
    return found.pop() if len(found) == 1 else None


# --- quantity ------------------------------------------------------------------------------------


def quantity(dose: Dose | None, frequency: Frequency | None, duration: Duration | None) -> int | None:
    """Units to dispense, for solid forms with a fixed schedule and a finite duration only."""
    if dose is None or frequency is None or duration is None:
        return None
    if dose.unit not in SOLID_UNITS or frequency.per_day is None or duration.days is None:
        return None
    return math.ceil(dose.value * frequency.per_day * duration.days)


# --- splitting a dictation into item phrases (development mock and pre-parse) --------------------

_LEAD = re.compile(
    r"^\s*(?:and\s+|also\s+|then\s+)?(?:please\s+)?(?:prescribe|give|start|add|rx|take)?\s*(?:tab(?:let)?s?\.?|cap(?:sule)?s?\.?|syrup|syp\.?|inj(?:ection)?\.?)?\s*",
    re.IGNORECASE,
)


def split_items(dictation: str) -> list[str]:
    parts = re.split(r"\n|;|(?<=[a-z0-9])\.\s+(?=[A-Z])|\band also\b|\bnext\b", dictation)
    return [p.strip(" ,.") for p in parts if p and p.strip(" ,.")]


_NAME_STOPWORDS = {
    "a", "an", "for", "x", "to", "at", "once", "twice", "thrice", "daily", "every", "after", "before",
    "with", "on", "in", "sos", "prn", "stat", "od", "bd", "bid", "tds", "tid", "qid", "hs",
}  # fmt: skip


def medicine_name_of(phrase: str) -> str | None:
    """Words before the first strength/dose/frequency token, keeping a brand number ("Dolo 650")."""
    body = _LEAD.sub("", phrase)
    tokens = body.split()
    name: list[str] = []
    for i, tok in enumerate(tokens):
        clean = tok.strip(",.").lower()
        nxt = tokens[i + 1].strip(",.").lower() if i + 1 < len(tokens) else ""
        if re.fullmatch(r"\d+(?:\.\d+)?", clean):
            if name and not re.match(r"(mg|mcg|g|ml|iu|%|units?|tab|cap)", nxt):
                name.append(tok.strip(",."))  # number that is part of a brand name
            break
        if clean in NUMBER_WORDS or clean in DOSE_UNITS or clean in _NAME_STOPWORDS:
            break
        if find_frequencies(clean) or re.fullmatch(r"\d+(?:mg|mcg|g|ml)", clean):
            break
        name.append(tok.strip(","))
    text = " ".join(name).strip()
    return text or None
