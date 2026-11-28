"""Turn a parsed dictation into prescription items. Ambiguity becomes a clarification, never a guess.

Rules (PHASE_4 § 4.2, CLINICAL_SAFETY.md rule 7):
- Every field the LLM returns must be grounded in the dictation (its numbers and most of its words appear
  there); ungrounded fields are dropped. A medicine name that is not in the dictation drops the item.
- Exact and synonym catalogue matches bind the item; a brand implies its strength. A fuzzy match is only a
  list of options. A name not in the catalogue can be kept as dictated, but the doctor must say so.
- Missing strength, dose, frequency or duration, a bare number without a unit, an implausible unit,
  conflicting frequencies, a sound-alike name and low ASR confidence each raise a clarification.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import utcnow
from app.modules.medicines import service as medicines
from app.modules.medicines.schemas import MedicineHit
from app.modules.prescriptions import parsing
from app.modules.prescriptions.lasa import sound_alikes
from app.modules.prescriptions.schemas import Clarification, Dictation, Option, RxItem, RxParse

LOW_ASR_CONFIDENCE = 0.75
_WORD = re.compile(r"[^\W\d_]{3,}", re.UNICODE)


@dataclass
class DraftStats:
    items_kept: int = 0
    items_dropped_unsourced: int = 0
    fields_dropped_ungrounded: int = 0
    clarifications: int = 0
    codes: dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "items_kept": self.items_kept,
            "items_dropped_unsourced": self.items_dropped_unsourced,
            "fields_dropped_ungrounded": self.fields_dropped_ungrounded,
            "clarifications": self.clarifications,
            "clarification_codes": self.codes,
        }


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def grounded(value: str | None, dictation: str) -> bool:
    """True when the value's numbers all appear in the dictation and most of its words do."""
    if not value or not value.strip():
        return False
    if not parsing.numbers_mentioned(value) <= parsing.numbers_mentioned(dictation):
        return False
    words = [w.lower() for w in _WORD.findall(value)]
    if not words:
        return True
    text = dictation.lower()
    return sum(w in text for w in words) / len(words) >= 0.6


def _norm(text: str | None) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def _bind_patch(hit: MedicineHit) -> dict[str, Any]:
    return {
        "medicine_id": str(hit.id),
        "generic_name": hit.generic_name,
        "brand_name": hit.brand_name,
        "strength": hit.strength,
        "dosage_form": hit.dosage_form,
        "route": hit.route,
        "catalogue_unverified": hit.unverified_source,
    }


def _label(hit: MedicineHit) -> str:
    brand = f" ({hit.brand_name})" if hit.brand_name else ""
    strength = f" {hit.strength}" if hit.strength else ""
    return f"{hit.generic_name}{strength} {hit.dosage_form}{brand}"


def apply_patch(item: RxItem, patch: dict[str, Any], source: str = "catalogue") -> None:
    for key, value in patch.items():
        if key.startswith("_") or not hasattr(item, key):
            continue
        setattr(item, key, value)
        if key in ("strength", "dosage_form", "route", "generic_name", "brand_name"):
            item.field_sources[key] = source  # type: ignore[assignment]


def apply_frequency(item: RxItem, freq: parsing.Frequency, words: str | None) -> None:
    item.frequency_code = freq.code
    item.frequency_text = words or freq.words or freq.code
    item.per_day = freq.per_day
    item.as_needed = freq.as_needed


def recompute_quantity(item: RxItem) -> None:
    dose = parsing.Dose(item.dose_value, item.dose_unit) if item.dose_value and item.dose_unit else None
    freq = (
        parsing.Frequency(item.frequency_code or "", item.per_day, item.as_needed)
        if item.frequency_code
        else None
    )
    duration = (
        parsing.Duration(item.duration_value, item.duration_unit)
        if item.duration_unit and (item.duration_value or item.duration_unit == "ongoing")
        else None
    )
    item.quantity = parsing.quantity(dose, freq, duration)


async def _catalogue_clarifications(
    session: AsyncSession, org_id: uuid.UUID, item: RxItem, bare_number: str | None
) -> list[Clarification]:
    """Bind the item to the catalogue when the match is trusted; otherwise ask."""
    name = item.medicine_name_text
    keep = Option(label=f"Keep “{name}” as dictated (not in the catalogue)", patch={"_unmatched": True})
    match = await medicines.match(session, org_id, name)
    if match.kind in ("exact", "synonym"):
        # A dictated brand ("Dolo 650") is that brand; a dictated generic ("paracetamol") is the plain
        # generic product, not every brand that contains it.
        brands = [h for h in match.candidates if h.brand_name and _norm(h.brand_name) == _norm(name)]
        if not brands:
            match.candidates = [h for h in match.candidates if not h.brand_name] or match.candidates
        if len(brands) == 1:
            brand = brands[0]
            if item.strength and _norm(item.strength) != _norm(brand.strength):
                return [
                    Clarification(
                        id=new_id("c"),
                        field="strength",
                        code="strength_conflict",
                        message=f"{brand.brand_name} is {brand.strength}, but {item.strength} was dictated.",
                        options=[
                            Option(label=_label(brand), patch=_bind_patch(brand)),
                            Option(
                                label=f"Keep {item.strength} (not this brand)", patch={"_unmatched": True}
                            ),
                        ],
                        key=f"strength_conflict:{_norm(name)}:{_norm(item.strength)}",
                    )
                ]
            apply_patch(item, _bind_patch(brand))
            return []
        candidates = [h for h in match.candidates if h.matched_on != "brand"] or match.candidates
        if item.dosage_form:
            candidates = [
                h for h in candidates if _norm(h.dosage_form) == _norm(item.dosage_form)
            ] or candidates
        if item.strength:
            same = [h for h in candidates if _norm(h.strength) == _norm(item.strength)]
            if len(same) == 1:
                apply_patch(item, _bind_patch(same[0]))
                return []
            if same:
                return [
                    Clarification(
                        id=new_id("c"),
                        field="dosage_form",
                        code="multiple_forms",
                        message=f"{name} {item.strength} exists in more than one form. Which one?",
                        options=[Option(label=_label(h), patch=_bind_patch(h)) for h in same],
                        key=f"multiple_forms:{_norm(name)}:{_norm(item.strength)}",
                    )
                ]
            return [
                Clarification(
                    id=new_id("c"),
                    field="strength",
                    code="strength_not_in_catalogue",
                    message=f"{item.strength} is not a listed strength of {name}.",
                    options=[
                        *(Option(label=_label(h), patch=_bind_patch(h)) for h in candidates[:6]),
                        Option(label=f"Keep {item.strength} as dictated", patch={"_unmatched": True}),
                    ],
                    key=f"strength_not_in_catalogue:{_norm(name)}:{_norm(item.strength)}",
                )
            ]
        if bare_number:
            numbered = [
                h for h in candidates if (h.strength or "").split(" ")[0] == bare_number
            ] or candidates
            return [
                Clarification(
                    id=new_id("c"),
                    field="strength",
                    code="unit_missing",
                    message=f"“{bare_number}” was said without a unit. Which strength?",
                    options=[Option(label=_label(h), patch=_bind_patch(h)) for h in numbered[:6]],
                    key=f"unit_missing:{_norm(name)}:{bare_number}",
                )
            ]
        return [
            Clarification(
                id=new_id("c"),
                field="strength",
                code="missing_strength",
                message=f"No strength was dictated for {name}. Which one?",
                options=[Option(label=_label(h), patch=_bind_patch(h)) for h in candidates[:6]],
                key=f"missing_strength:{_norm(name)}",
            )
        ]
    if match.kind == "fuzzy":
        return [
            Clarification(
                id=new_id("c"),
                field="medicine_name_text",
                code="fuzzy_match",
                message=f"“{name}” is not an exact catalogue name. Did you mean:",
                options=[*(Option(label=_label(h), patch=_bind_patch(h)) for h in match.candidates), keep],
                key=f"fuzzy_match:{_norm(name)}",
            )
        ]
    return [
        Clarification(
            id=new_id("c"),
            field="medicine_name_text",
            code="not_in_catalogue",
            message=f"“{name}” is not in the medicine catalogue. Check the name.",
            options=[keep],
            key=f"not_in_catalogue:{_norm(name)}",
        )
    ]


async def assess(
    session: AsyncSession,
    org_id: uuid.UUID,
    item: RxItem,
    *,
    frequency_candidates: list[parsing.Frequency] | None = None,
    bare_number: str | None = None,
    low_confidence: bool = False,
) -> RxItem:
    """(Re)compute an item's catalogue binding and clarifications. Answered questions stay answered."""
    found: list[Clarification] = []
    if not item.medicine_id:
        found += await _catalogue_clarifications(session, org_id, item, bare_number)
    name_for_strength = item.medicine_id is None and not any(c.field == "strength" for c in found)
    if name_for_strength and not item.strength:
        found.append(
            Clarification(
                id=new_id("c"),
                field="strength",
                code="missing_strength",
                message=f"No strength was dictated for {item.medicine_name_text}.",
                key=f"missing_strength:{_norm(item.medicine_name_text)}",
            )
        )
    if item.strength:
        m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*g", item.strength.strip().lower())
        if m and float(m.group(1)) >= 10 and (item.dosage_form or "").endswith(("tablet", "capsule")):
            found.append(
                Clarification(
                    id=new_id("c"),
                    field="strength",
                    code="unit_implausible",
                    message=f"{item.strength} per {item.dosage_form} is implausible. Check the unit.",
                    key=f"unit_implausible:{_norm(item.strength)}",
                )
            )
    if item.dose_value is None:
        found.append(
            Clarification(
                id=new_id("c"),
                field="dose_value",
                code="missing_dose",
                message="The amount per dose was not dictated (e.g. one tablet).",
                key="missing_dose",
            )
        )
    if frequency_candidates is not None and len(frequency_candidates) > 1:
        found.append(
            Clarification(
                id=new_id("c"),
                field="frequency_code",
                code="conflicting_instructions",
                message="More than one frequency was dictated. Which is right?",
                options=[
                    Option(
                        label=f.code,
                        patch={
                            "frequency_code": f.code,
                            "frequency_text": f.code,
                            "per_day": f.per_day,
                            "as_needed": f.as_needed,
                        },
                    )
                    for f in frequency_candidates
                ],
                key="conflicting_instructions:" + ",".join(sorted(f.code for f in frequency_candidates)),
            )
        )
    elif item.frequency_code is None:
        found.append(
            Clarification(
                id=new_id("c"),
                field="frequency_code",
                code="missing_frequency",
                message="How often was not dictated (e.g. twice daily, 1-0-1).",
                key="missing_frequency",
            )
        )
    if item.duration_unit is None:
        found.append(
            Clarification(
                id=new_id("c"),
                field="duration_value",
                code="missing_duration",
                message="How long was not dictated (e.g. for 5 days, or continue).",
                key="missing_duration",
            )
        )
    for name in {_norm(item.generic_name), _norm(item.medicine_name_text)} - {""}:
        for other in sound_alikes(name):
            found.append(
                Clarification(
                    id=new_id("c"),
                    field="medicine_name_text",
                    code="sound_alike",
                    message=f"{name} sounds like {other}. Confirm which medicine was meant.",
                    options=[
                        Option(label=f"Confirm {name}", patch={}),
                        Option(
                            label=f"It was {other}",
                            patch={
                                "medicine_name_text": other,
                                "medicine_id": None,
                                "generic_name": None,
                                "brand_name": None,
                                "strength": item.strength,
                                "_rematch": True,
                            },
                        ),
                    ],
                    key=f"sound_alike:{name}:{other}",
                )
            )
    if low_confidence:
        found.append(
            Clarification(
                id=new_id("c"),
                field="medicine_name_text",
                code="low_asr_confidence",
                message="Speech recognition was unsure about this item. Check the name and numbers.",
                options=[Option(label="Checked: correct as shown", patch={})],
                key=f"low_asr_confidence:{_norm(item.source_quote)}",
            )
        )
    # Same question (key) as before: keep it as it was (answered stays answered, ids stay stable). A question
    # that no longer arises (e.g. a missing field the doctor has since entered) is kept as resolved.
    old = {c.key: c for c in item.clarifications if c.key}
    current_keys = {c.key for c in found}
    merged = [old.get(c.key, c) for c in found]
    for key, clar in old.items():
        if key not in current_keys:
            if clar.status == "open":
                clar.status, clar.resolution_label = "resolved", "No longer applies after an edit"
                clar.resolved_at = utcnow()
            merged.append(clar)
    item.clarifications = merged
    recompute_quantity(item)
    item.item_status = "needs_clarification" if item.open_clarifications else "unverified"
    return item


async def items_from_parse(
    session: AsyncSession,
    org_id: uuid.UUID,
    parsed: RxParse,
    dictation: Dictation,
    start_position: int,
) -> tuple[list[RxItem], DraftStats]:
    stats = DraftStats()
    text = dictation.text
    low = dictation.asr_confidence is not None and dictation.asr_confidence < LOW_ASR_CONFIDENCE
    items: list[RxItem] = []
    for parsed_item in parsed.items:
        if not grounded(parsed_item.medicine_name_text, text):
            stats.items_dropped_unsourced += 1  # a medicine the doctor did not say
            continue
        quote = parsed_item.source_quote if grounded(parsed_item.source_quote, text) else None
        basis = quote or parsed_item.medicine_name_text
        name = parsed_item.medicine_name_text.strip()
        bare_from_name: str | None = None
        trailing = re.fullmatch(r"(.*\D)\s+(\d+(?:\.\d+)?)", name)
        if trailing and not parsing.parse_strength(parsed_item.strength_text or ""):
            # "Paracetamol 650": a brand name with a number, or a strength said without its unit?
            # Only a catalogue name decides; if just the name without the number is known, ask for the unit.
            whole = await medicines.match(session, org_id, name)
            base = await medicines.match(session, org_id, trailing.group(1))
            if whole.kind not in ("exact", "synonym") and base.kind in ("exact", "synonym"):
                name, bare_from_name = trailing.group(1).strip(), trailing.group(2)

        def take(value: str | None, basis: str = basis) -> str:
            if value and grounded(value, text):
                return value
            if value:
                stats.fields_dropped_ungrounded += 1
            return basis

        item = RxItem(
            id=new_id("it"),
            position=start_position + len(items),
            medicine_name_text=name,
            provenance="doctor_dictated",
            source_dictation_ids=[dictation.id],
            source_quote=quote,
        )
        strength = parsing.parse_strength(take(parsed_item.strength_text))
        if strength:
            item.strength, item.field_sources["strength"] = strength, "dictation"
        dose = parsing.parse_dose(take(parsed_item.dose_text))
        if dose:
            item.dose_value, item.dose_unit = dose.value, dose.unit
        frequency_words = take(parsed_item.frequency_text)
        candidates = parsing.find_frequencies(frequency_words)
        if len(candidates) == 1:
            apply_frequency(item, candidates[0], parsed_item.frequency_text)
        duration = parsing.parse_duration(take(parsed_item.duration_text))
        if duration:
            item.duration_value, item.duration_unit = duration.value, duration.unit
        route = parsing.parse_route(take(parsed_item.route_text))
        if route:
            item.route, item.field_sources["route"] = route, "dictation"
        item.instructions = parsing.parse_food_timing(take(parsed_item.instructions_text))
        bare = (bare_from_name or parsing.bare_number_after_name(basis)) if not strength else None
        await assess(
            session, org_id, item, frequency_candidates=candidates, bare_number=bare, low_confidence=low
        )
        stats.items_kept += 1
        for c in item.open_clarifications:
            stats.clarifications += 1
            stats.codes[c.code] = stats.codes.get(c.code, 0) + 1
        items.append(item)
    return items, stats


def dev_mock_parse(dictation: str) -> dict[str, Any]:
    """Development-only stand-in for the LLM: split the dictation and keep each phrase verbatim."""
    items = []
    for phrase in parsing.split_items(dictation):
        name = parsing.medicine_name_of(phrase)
        if name:
            items.append({"medicine_name_text": name, "source_quote": phrase})
    return RxParse.model_validate({"items": items}).model_dump()
