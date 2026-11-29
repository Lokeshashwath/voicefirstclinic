"""Post-validation of LLM output: rules are enforced in code, not trusted to the prompt.

- Items must cite existing transcript segments; unsourced items are dropped.
- Numbers in an item must appear in the cited segments (original, correction or translation).
- doctor_observed / doctor_confirmed must cite at least one doctor segment, otherwise downgraded.
- Clinical-judgement sections (assessment, diagnosis, treatment plan) need a doctor source; otherwise
  the content becomes an AI suggestion, never a documented fact.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.ai.safety.terms import numbers_in, spoken_numbers
from app.modules.scribe.schemas import (
    DOCTOR_ONLY_SECTIONS,
    NoteItem,
    ScribeDraft,
    ScribeExtraction,
    Suggestion,
)


@dataclass(frozen=True)
class Segment:
    id: str
    speaker: str
    texts: tuple[str, ...]  # original, correction, translation


@dataclass
class ValidationStats:
    kept: int = 0
    dropped_unsourced: int = 0
    dropped_number_mismatch: int = 0
    downgraded_provenance: int = 0
    moved_to_suggestions: int = 0
    suggestions_dropped_unsourced: int = 0
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {k: v for k, v in self.__dict__.items() if k != "notes"}


def _numbers_supported(text: str, segments: list[Segment]) -> bool:
    needed = numbers_in(text)
    if not needed:
        return True
    # Sources may say a number as a word ("three days", "ಮೂರು ದಿನ") where the note writes "3 days".
    available = spoken_numbers(" ".join(t for s in segments for t in s.texts))
    return not (needed - available)


def validate(
    extraction: ScribeExtraction, segments: list[Segment], *, only_section: str | None = None
) -> tuple[ScribeDraft, ValidationStats]:
    by_id = {s.id: s for s in segments}
    stats = ValidationStats()
    draft = ScribeDraft()
    suggestions: list[Suggestion] = []

    for item in extraction.items:
        if only_section and item.section != only_section:
            continue
        cited = [by_id[i] for i in dict.fromkeys(item.source_segment_ids) if i in by_id]
        if not cited:
            stats.dropped_unsourced += 1
            continue
        if not _numbers_supported(item.text, cited):
            stats.dropped_number_mismatch += 1
            continue
        has_doctor = any(s.speaker == "doctor" for s in cited)
        provenance = item.provenance
        if provenance in ("doctor_observed", "doctor_confirmed") and not has_doctor:
            provenance = "patient_reported"
            stats.downgraded_provenance += 1
        if item.section in DOCTOR_ONLY_SECTIONS and not (has_doctor and provenance != "patient_reported"):
            suggestions.append(
                Suggestion(
                    section=item.section,
                    text=item.text,
                    rationale="Not stated by the doctor; for the doctor to confirm.",
                    source_segment_ids=[s.id for s in cited],
                )
            )
            stats.moved_to_suggestions += 1
            continue
        draft.sections[item.section].items.append(
            NoteItem(
                text=item.text.strip(),
                provenance=provenance,
                source_segment_ids=[s.id for s in cited],
            )
        )
        stats.kept += 1

    for sug in extraction.suggestions:
        if only_section and sug.section != only_section:
            continue
        cited_ids = [i for i in dict.fromkeys(sug.source_segment_ids) if i in by_id]
        if sug.source_segment_ids and not cited_ids:
            stats.suggestions_dropped_unsourced += 1
            continue
        suggestions.append(
            Suggestion(
                section=sug.section,
                text=sug.text.strip(),
                rationale=sug.rationale.strip(),
                source_segment_ids=cited_ids,
            )
        )
    draft.ai_suggestions = suggestions
    return draft.normalized(), stats
