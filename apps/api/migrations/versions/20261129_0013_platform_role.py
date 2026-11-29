"""platform admin database role

A separate, narrower role for the platform console (super admins). The app role is granted membership so the
request can ``SET LOCAL ROLE`` into it (app.core.db.use_platform_role); it can log in to nothing itself. It
reaches only tenant-lifecycle tables, never clinical ones: a bug or a stolen platform session cannot read a
patient, a note or a transcript. RLS still applies (no BYPASSRLS). New tables get no grant by default.

Revision ID: 0013
Revises: 0012
Create Date: 2026-11-29 09:00:00+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from migrations.helpers import app_role

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# table -> privileges. Column lists keep encrypted or secret columns out of reach.
GRANTS: tuple[tuple[str, str], ...] = (
    ("plans", "SELECT, INSERT, UPDATE"),
    ("subscriptions", "SELECT, INSERT, UPDATE"),
    ("usage_counters", "SELECT, INSERT, UPDATE"),
    ("organizations", "SELECT, UPDATE"),
    ("roles", "SELECT"),
    ("user_roles", "SELECT"),
    ("users", "SELECT (id, organization_id, status, deleted_at)"),
    ("auth_sessions", "SELECT (id, user_id, revoked_at, expires_at), UPDATE (revoked_at, revoked_reason)"),
    ("ehr_connections", "SELECT (id, organization_id)"),
    (
        "ai_usage_records",
        "SELECT (organization_id, created_at, capability, unit_type, input_units, output_units, outcome)",
    ),
    ("audit_logs", "SELECT, INSERT"),
)


def platform_role() -> str:
    return f"{app_role()}_platform"  # app_role() is validated against a strict identifier pattern


def upgrade() -> None:
    role, app = platform_role(), app_role()
    op.execute(
        f"DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "  # noqa: S608
        f"CREATE ROLE {role} NOLOGIN NOBYPASSRLS NOINHERIT; END IF; END $$"
    )
    op.execute(f"GRANT {role} TO {app}")
    op.execute(f"GRANT USAGE ON SCHEMA public TO {role}")
    for table, privileges in GRANTS:
        op.execute(f"GRANT {privileges} ON {table} TO {role}")


def downgrade() -> None:
    role = platform_role()
    for table, _ in GRANTS:
        op.execute(f"REVOKE ALL ON {table} FROM {role}")
    op.execute(f"REVOKE USAGE ON SCHEMA public FROM {role}")
    op.execute(f"REVOKE {role} FROM {app_role()}")
    # The role itself is cluster-wide and may serve other databases (test, staging): it is left in place.
