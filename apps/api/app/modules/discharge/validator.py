"""Discharge validator: rules enforced in code, not trusted to the prompt.

- Every item must cite existing sources of a type allowed for its section; otherwise it is dropped.
- Every number must appear in the cited sources.
- Every date must equal the admission or discharge date exactly; dates are never generated.
- A discharge medication must cite an approved prescription item or the doctor's dictation, and its name
  must appear there.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import asdict, dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.modules.discharge.schemas import AI_SECTIONS, DischargeExtraction, DItem, DSection
from app.modules.discharge.sources import Source
from app.modules.prescriptions.parsing import numbers_mentioned

ALLOWED_TYPES: dict[str, set[str]] = {
    "admission_diagnosis": {"encounter", "condition", "clinical_note", "dictation"},
    "treatment_provided": {"prescription", "clinical_note", "dictation"},
    "discharge_medications": {"prescription", "dictation"},
    "discharge_condition": {"encounter", "clinical_note", "dictation"},
}
_ANY = {"encounter", "condition", "clinical_note", "prescription", "dictation"}

_MONTHS = {
    m: i
    for i, m in enumerate(
        ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1
    )
}
_MON = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
_DATE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b"), "ymd"),
    (re.compile(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})\b"), "dmy"),
    (re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+{_MON},?\s+(\d{{4}})\b", re.I), "d_mon_y"),
    (re.compile(rf"\b{_MON}\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b", re.I), "mon_d_y"),
]


def dates_in(text: str) -> list[date | None]:
    """Dates written in the text (None for something date-shaped that is not a valid date)."""
    found: list[date | None] = []
    for pattern, kind in _DATE_PATTERNS:
        for m in pattern.finditer(text):
            g = m.groups()
            try:
                if kind == "ymd":
                    found.append(date(int(g[0]), int(g[1]), int(g[2])))
                elif kind == "dmy":
                    year = int(g[2]) + (2000 if len(g[2]) == 2 else 0)
                    found.append(date(year, int(g[1]), int(g[0])))
                elif kind == "d_mon_y":
                    found.append(date(int(g[2]), _MONTHS[g[1][:3].lower()], int(g[0])))
                else:
                    found.append(date(int(g[2]), _MONTHS[g[0][:3].lower()], int(g[1])))
            except ValueError:
                found.append(None)
    return found


@dataclass
class DischargeStats:
    kept: int = 0
    dropped_unsourced: int = 0
    dropped_number_mismatch: int = 0
    dropped_fabricated_date: int = 0
    dropped_medication_unsourced: int = 0

    def as_dict(self) -> dict[str, int]:
        return asdict(self)


def validate(
    extraction: DischargeExtraction,
    sources: dict[str, Source],
    allowed_dates: set[date],
) -> tuple[dict[str, DSection], DischargeStats]:
    stats = DischargeStats()
    sections: dict[str, DSection] = {}
    for key in AI_SECTIONS:
        items: list[DItem] = []
        allowed = ALLOWED_TYPES.get(key, _ANY)
        for extracted in getattr(extraction, key):
            text = extracted.text.strip()
            cited = [sources[s] for s in dict.fromkeys(extracted.source_ids) if s in sources]
            cited = [s for s in cited if s.ref.type in allowed]
            if not text or not cited:
                stats.dropped_unsourced += 1
                continue
            cited_text = " ".join(s.text for s in cited)
            if not numbers_mentioned(text) <= numbers_mentioned(cited_text):
                stats.dropped_number_mismatch += 1
                continue
            written_dates = dates_in(text)
            if any(d is None or d not in allowed_dates for d in written_dates):
                stats.dropped_fabricated_date += 1
                continue
            if key == "discharge_medications":
                name = next((w for w in re.findall(r"[^\W\d_]{4,}", text.lower())), "")
                if not name or name not in cited_text.lower():
                    stats.dropped_medication_unsourced += 1
                    continue
            items.append(
                DItem(id=f"i_{uuid.uuid4().hex[:10]}", text=text, sources=[s.ref for s in cited], origin="ai")
            )
            stats.kept += 1
        sections[key] = DSection(status="documented" if items else "not_documented", items=items)
    return sections, stats


def allowed_dates_for(
    admitted_at: datetime | None, discharged_at: datetime | None, tz: ZoneInfo
) -> set[date]:
    """The admission and discharge dates as the clinic sees them (local time zone)."""
    return {d.astimezone(tz).date() for d in (admitted_at, discharged_at) if d is not None}
