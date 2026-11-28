"""Per-item safety checks: allergy (hard), dose against sourced rules (hard if exceeded).

Results are stored on the item with their source and time, and re-run on every change. A warning that was
already acknowledged stays acknowledged only if the same finding recurs (same key); a new finding is new.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import utcnow
from app.modules.medicines.models import Medicine
from app.modules.patients.models import PatientAllergy
from app.modules.prescriptions.models import DoseRule
from app.modules.prescriptions.schemas import DoseCheck, RxItem, RxWarning

# Allergy wording → catalogue drug_class (plural and common lay forms).
CLASS_ALIASES = {
    "penicillin": "penicillin",
    "penicillins": "penicillin",
    "cephalosporin": "cephalosporin",
    "cephalosporins": "cephalosporin",
    "nsaid": "nsaid",
    "nsaids": "nsaid",
    "sulfa": "sulfonamide",
    "sulpha": "sulfonamide",
    "sulfa drugs": "sulfonamide",
    "sulfonamide": "sulfonamide",
    "sulfonamides": "sulfonamide",
    "macrolide": "macrolide",
    "macrolides": "macrolide",
    "fluoroquinolone": "fluoroquinolone",
    "fluoroquinolones": "fluoroquinolone",
    "quinolones": "fluoroquinolone",
    "tetracycline": "tetracycline",
    "tetracyclines": "tetracycline",
    "statin": "statin",
    "statins": "statin",
}


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


@dataclass(frozen=True)
class AllergyFact:
    id: str
    substance: str
    severity: str
    reaction: str | None


async def active_allergies(
    session: AsyncSession, org_id: uuid.UUID, patient_id: uuid.UUID
) -> list[AllergyFact]:
    rows = (
        (
            await session.execute(
                select(PatientAllergy).where(
                    PatientAllergy.organization_id == org_id,
                    PatientAllergy.patient_id == patient_id,
                    PatientAllergy.clinical_status == "active",
                    PatientAllergy.verification_status.not_in(("refuted", "entered_in_error")),
                    PatientAllergy.deleted_at.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    return [AllergyFact(str(a.id), a.substance_text, a.severity, a.reaction) for a in rows]


async def catalogue_facts(
    session: AsyncSession, org_id: uuid.UUID, item: RxItem
) -> tuple[set[str], str | None]:
    """Names (generic components, brand, synonyms) and class for an item, from the catalogue when matched."""
    names: set[str] = set()
    drug_class: str | None = None
    for text in (item.generic_name, item.brand_name, item.medicine_name_text):
        if text:
            names.add(_norm(text))
            names.update(_norm(p) for p in text.split("+") if p.strip())
    if item.medicine_id:
        med = (
            await session.execute(
                select(Medicine).where(
                    Medicine.id == uuid.UUID(item.medicine_id),
                    or_(Medicine.organization_id.is_(None), Medicine.organization_id == org_id),
                )
            )
        ).scalar_one_or_none()
        if med:
            names.update(_norm(s) for s in med.synonyms or [])
            drug_class = med.drug_class
    return names, drug_class


def allergy_warnings(
    item_names: set[str], drug_class: str | None, allergies: Sequence[AllergyFact]
) -> list[RxWarning]:
    warnings: list[RxWarning] = []
    for allergy in allergies:
        substance = _norm(allergy.substance)
        by_name = substance in item_names or any(
            re.search(rf"\b{re.escape(substance)}\b", n) for n in item_names
        )
        by_class = drug_class is not None and CLASS_ALIASES.get(substance, substance) == drug_class
        if not (by_name or by_class):
            continue
        why = "this medicine" if by_name else f"a {drug_class} (same class)"
        reaction = f", reaction: {allergy.reaction}" if allergy.reaction else ""
        warnings.append(
            RxWarning(
                id=f"w_allergy_{allergy.id[:8]}",
                code="allergy",
                severity="hard",
                message=f"Recorded allergy to {allergy.substance}: {why}.",
                detail=f"Severity: {allergy.severity}{reaction}.",
                source="patient_allergies",
                key=f"allergy:{allergy.id}",
            )
        )
    return warnings


# --- dose -----------------------------------------------------------------------------------------------

_MG = {"mg": 1.0, "mcg": 0.001, "g": 1000.0}


def strength_mg(strength: str | None) -> float | None:
    """Milligrams per unit for single-ingredient solid strengths ("650 mg"); None otherwise."""
    if not strength or "+" in strength or "/" in strength:
        return None
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(mg|mcg|g)", strength.strip().lower())
    return float(m.group(1)) * _MG[m.group(2)] if m else None


async def dose_check(
    session: AsyncSession, org_id: uuid.UUID, item: RxItem, age_years: int | None
) -> tuple[DoseCheck, list[RxWarning]]:
    generic = _norm(item.generic_name) if item.generic_name else None
    if not generic:
        return DoseCheck(status="not_computable", message="Dose not checked: medicine not identified."), []
    rules = (
        (
            await session.execute(
                select(DoseRule).where(
                    DoseRule.generic_name == generic,
                    or_(DoseRule.organization_id.is_(None), DoseRule.organization_id == org_id),
                )
            )
        )
        .scalars()
        .all()
    )
    applicable = [
        r
        for r in rules
        if (r.route is None or r.route == item.route)
        and age_years is not None
        and (r.age_min_years is None or age_years >= r.age_min_years)
        and (r.age_max_years is None or age_years <= r.age_max_years)
    ]
    if not applicable:
        why = " for this patient's age" if rules and age_years is not None else ""
        if rules and age_years is None:
            why = " (patient age unknown)"
        return DoseCheck(status="no_rule", message=f"No dose rule available{why}."), []
    rule = min(applicable, key=lambda r: (r.age_max_years or 200) - (r.age_min_years or 0))
    per_unit = strength_mg(item.strength)
    if per_unit is None or item.dose_value is None or item.dose_unit not in ("tablet", "capsule"):
        return DoseCheck(
            status="not_computable",
            message="Dose rule found, but this dose cannot be computed in mg.",
            source=rule.source_citation,
        ), []
    single = per_unit * item.dose_value
    daily = single * item.per_day if item.per_day else None
    warnings: list[RxWarning] = []
    if rule.max_single_dose_mg is not None and single > rule.max_single_dose_mg:
        warnings.append(
            RxWarning(
                id=f"w_single_{str(rule.id)[:8]}",
                code="dose_exceeds_single",
                severity="hard",
                message=f"Single dose {single:g} mg exceeds the maximum {rule.max_single_dose_mg:g} mg.",
                source=rule.source_citation,
                key=f"single:{rule.id}:{single:g}",
            )
        )
    if rule.max_daily_dose_mg is not None and daily is not None and daily > rule.max_daily_dose_mg:
        warnings.append(
            RxWarning(
                id=f"w_daily_{str(rule.id)[:8]}",
                code="dose_exceeds_daily",
                severity="hard",
                message=f"Daily dose {daily:g} mg exceeds the maximum {rule.max_daily_dose_mg:g} mg.",
                source=rule.source_citation,
                key=f"daily:{rule.id}:{daily:g}",
            )
        )
    status = "exceeds" if warnings else "within_limits"
    message = "Dose exceeds the rule." if warnings else "Within the dose rule."
    return DoseCheck(status=status, message=message, source=rule.source_citation), warnings


def merge_warnings(previous: Sequence[RxWarning], current: Sequence[RxWarning]) -> list[RxWarning]:
    """Keep the acknowledgement of a finding that recurs unchanged; new findings start unacknowledged."""
    acknowledged = {w.key: w for w in previous if w.acknowledged and w.key}
    merged = []
    for w in current:
        old = acknowledged.get(w.key)
        if old:
            w = w.model_copy(
                update={
                    k: getattr(old, k)
                    for k in ("acknowledged", "override_reason", "acknowledged_by", "acknowledged_at")
                }
            )
        merged.append(w)
    return merged


async def validate_item(
    session: AsyncSession,
    org_id: uuid.UUID,
    item: RxItem,
    allergies: Sequence[AllergyFact],
    age_years: int | None,
) -> RxItem:
    names, drug_class = await catalogue_facts(session, org_id, item)
    found = allergy_warnings(names, drug_class, allergies)
    check, dose_warnings = await dose_check(session, org_id, item, age_years)
    item.warnings = merge_warnings(item.warnings, [*found, *dose_warnings])
    item.dose_check = check
    item.checked_at = utcnow()
    return item
