# ruff: noqa: E501  (plan data reads best one plan per line)
"""The feature and metric vocabulary, and the starting plan definitions.

Plans are rows in ``plans`` (seeded by migration 0008 from ``DEFAULT_PLANS``) and are edited by a super admin.
Nothing here is a price: ``price_amount`` starts empty and the product owner sets it. The limit values below are
starting points for the owner to review, not commitments.
"""

from __future__ import annotations

from typing import Any

FEATURES: dict[str, str] = {
    "translator": "Live voice translator",
    "scribe": "AI medical scribe",
    "prescriptions": "Prescriptions",
    "discharge_summaries": "Admissions and discharge summaries",
    "patient_history": "Cited patient history",
    "ehr_integration": "EHR integrations",
    "departments": "Departments",
    "custom_roles": "Custom roles",
    "ai_provider_overrides": "Per-organization AI provider settings",
    "white_label": "Branding (logo, colours, letterhead)",
    "api_access": "API access for partners",
    "reports": "Reports",
}

# metric key -> (label, unit). Limits are per calendar month unless the metric is a count of current things.
METRICS: dict[str, tuple[str, str]] = {
    "doctor_seats": ("Doctor seats", "doctors"),
    "staff_seats": ("Staff seats (all users)", "users"),
    "ai_audio_minutes": ("AI audio minutes this month", "minutes"),
    "ai_llm_tokens": ("AI text tokens this month", "tokens"),
    "ehr_connections": ("EHR connections", "connections"),
}
MONTHLY_METRICS = frozenset({"ai_audio_minutes", "ai_llm_tokens"})

_CORE = ["translator", "scribe", "prescriptions", "patient_history", "reports"]
DEFAULT_PLANS: list[dict[str, Any]] = [
    {
        "key": "individual",
        "name": "Individual doctor",
        "features": _CORE,
        "limits": {"doctor_seats": 1, "staff_seats": 3, "ai_audio_minutes": 1500, "ai_llm_tokens": 2_000_000, "ehr_connections": 0},
        "sort_order": 1,
    },
    {
        "key": "clinic",
        "name": "Clinic",
        "features": [*_CORE, "discharge_summaries", "departments"],
        "limits": {"doctor_seats": 10, "staff_seats": 30, "ai_audio_minutes": 10_000, "ai_llm_tokens": 15_000_000, "ehr_connections": 0},
        "sort_order": 2,
    },
    {
        "key": "hospital",
        "name": "Hospital",
        "features": [*_CORE, "discharge_summaries", "departments", "ehr_integration", "custom_roles", "white_label"],
        "limits": {"doctor_seats": 200, "staff_seats": 1000, "ai_audio_minutes": 100_000, "ai_llm_tokens": 150_000_000, "ehr_connections": 5},
        "sort_order": 3,
    },
    {
        "key": "enterprise",
        "name": "Enterprise",
        "features": sorted(FEATURES),
        "limits": {},  # no limit is set: unlimited until an administrator sets one
        "sort_order": 4,
    },
]  # fmt: skip
