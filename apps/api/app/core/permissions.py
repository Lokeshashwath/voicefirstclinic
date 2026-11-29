"""Permission registry and system role definitions (seeded by migration, checked per request)."""

from __future__ import annotations

PERMISSIONS: dict[str, str] = {
    "patient:read": "View patient records",
    "patient:write": "Create and edit patient records",
    "patient:merge": "Merge duplicate patient records",
    "consultation:conduct": "Run consultations and record audio (with consent)",
    "translation:use": "Use the live translator",
    "note:edit": "Edit clinical note drafts",
    "note:approve": "Approve, reject and amend clinical notes",
    "rx:draft": "Draft prescriptions",
    "rx:sign": "Verify, approve and sign prescriptions",
    "discharge:draft": "Draft discharge summaries",
    "discharge:approve": "Approve discharge summaries",
    "document:read": "View and download clinical documents",
    "integration:manage": "Configure EHR integrations",
    "sync:approve": "Send approved documents to an EHR",
    "audit:read": "View audit logs and patient access history",
    "org:manage": "Manage organization settings",
    "user:manage": "Invite and manage staff",
    "billing:manage": "Manage subscription and usage",
}

SYSTEM_ROLES: dict[str, tuple[str, list[str]]] = {
    "super_admin": ("Super administrator", sorted(PERMISSIONS)),
    "org_admin": (
        "Organization administrator",
        [
            "patient:read",
            "patient:write",
            "patient:merge",
            "translation:use",
            "document:read",
            "integration:manage",
            "audit:read",
            "org:manage",
            "user:manage",
            "billing:manage",
        ],
    ),
    "doctor": (
        "Doctor",
        [
            "patient:read",
            "patient:write",
            "consultation:conduct",
            "translation:use",
            "note:edit",
            "note:approve",
            "rx:draft",
            "rx:sign",
            "discharge:draft",
            "discharge:approve",
            "document:read",
            "sync:approve",
        ],
    ),
    "nurse": (
        "Nurse",
        [
            "patient:read",
            "patient:write",
            "consultation:conduct",
            "translation:use",
            "note:edit",
            "discharge:draft",
            "document:read",
        ],
    ),
    "receptionist": ("Receptionist", ["patient:read", "patient:write"]),
}

# Roles an organization admin may assign when inviting staff (super_admin is platform-only).
ASSIGNABLE_ROLES = ("org_admin", "doctor", "nurse", "receptionist")
