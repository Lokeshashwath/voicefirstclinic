"""Reusable migration helpers: RLS, privileges, partitions, seeds.

Kept separate from app code so migrations stay reproducible even if app code changes.
"""

from __future__ import annotations

import os
import re
import uuid

import sqlalchemy as sa
from alembic import op

# Snapshot of tenant tables protected by RLS at revision 0001 (later revisions extend it).
RLS_TABLES = (
    "departments",
    "doctors",
    "patients",
    "patient_identifiers",
    "patient_allergies",
    "patient_conditions",
    "patient_medications",
    "ai_usage_records",
)
APPEND_ONLY_TABLES = ("audit_logs",)
PARTITIONED_TABLES = ("audit_logs", "ai_usage_records")

_IDENT = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")

TENANT_PREDICATE = "organization_id = NULLIF(current_setting('app.current_org_id', true), '')::uuid"


def app_role() -> str:
    role = os.environ.get("POSTGRES_APP_USER", "app_user")
    if not _IDENT.match(role):
        raise ValueError(f"Invalid POSTGRES_APP_USER identifier: {role!r}")
    return role


def enable_rls(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY tenant_isolation ON {table} "
        f"USING ({TENANT_PREDICATE}) WITH CHECK ({TENANT_PREDICATE})"
    )


def global_read_policies(table: str) -> list[str]:
    """SQL for reference tables with global rows (organization_id NULL).

    Every tenant can READ global rows and its own, but INSERT, UPDATE and DELETE only its own. Separate
    per-command policies matter: a single policy's USING clause also governs DELETE, which would let a
    tenant delete global rows. Not FORCEd, so the owner role (seeder, migrations) maintains global rows.
    """
    own = TENANT_PREDICATE
    return [
        f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY",
        f"CREATE POLICY read_tenant_or_global ON {table} FOR SELECT USING (organization_id IS NULL OR {own})",
        f"CREATE POLICY insert_own ON {table} FOR INSERT WITH CHECK ({own})",
        f"CREATE POLICY update_own ON {table} FOR UPDATE USING ({own}) WITH CHECK ({own})",
        f"CREATE POLICY delete_own ON {table} FOR DELETE USING ({own})",
    ]


def enable_rls_global_read(table: str) -> None:
    for statement in global_read_policies(table):
        op.execute(statement)


def grant_app_privileges(role: str, append_only: tuple[str, ...]) -> None:
    """The app role can read/write normal tables, but only INSERT/SELECT on append-only ones."""
    op.execute(
        # role is validated against a strict identifier regex in app_role()
        f"DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "  # noqa: S608
        f"CREATE ROLE {role} NOLOGIN NOBYPASSRLS; END IF; END $$"
    )
    op.execute(f"GRANT USAGE ON SCHEMA public TO {role}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {role}")
    op.execute(
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {role}"
    )
    for table in append_only:
        op.execute(f"REVOKE UPDATE, DELETE, TRUNCATE ON {table} FROM {role}")
    op.execute(f"REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON alembic_version FROM {role}")
    op.execute(f"GRANT EXECUTE ON FUNCTION ensure_monthly_partitions(text, integer) TO {role}")


def create_partition_function() -> None:
    """ensure_monthly_partitions(table, months_ahead): idempotently creates monthly range partitions.

    SECURITY DEFINER so the maintenance job (running as the app role) can create partitions,
    restricted to the known partitioned tables.
    """
    op.execute(
        """
CREATE OR REPLACE FUNCTION ensure_monthly_partitions(p_table text, p_months_ahead integer)
RETURNS integer
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $fn$
DECLARE
  start_month date := date_trunc('month', now())::date;
  m integer;
  part_start date;
  part_end date;
  part_name text;
  created integer := 0;
BEGIN
  IF p_table NOT IN ('audit_logs', 'ai_usage_records') THEN
    RAISE EXCEPTION 'table % is not a managed partitioned table', p_table;
  END IF;
  FOR m IN 0..GREATEST(p_months_ahead, 0) LOOP
    part_start := (start_month + make_interval(months => m))::date;
    part_end := (part_start + interval '1 month')::date;
    part_name := format('%s_%s', p_table, to_char(part_start, 'YYYY_MM'));
    IF to_regclass(part_name) IS NULL THEN
      EXECUTE format('CREATE TABLE %I PARTITION OF %I FOR VALUES FROM (%L) TO (%L)',
                     part_name, p_table, part_start, part_end);
      created := created + 1;
    END IF;
  END LOOP;
  RETURN created;
END
$fn$;
"""
    )


def seed_roles_and_permissions() -> None:
    from app.core.permissions import PERMISSIONS, SYSTEM_ROLES

    permissions = sa.table(
        "permissions",
        sa.column("id", sa.Uuid),
        sa.column("key", sa.String),
        sa.column("description", sa.String),
    )
    roles = sa.table(
        "roles",
        sa.column("id", sa.Uuid),
        sa.column("organization_id", sa.Uuid),
        sa.column("key", sa.String),
        sa.column("name", sa.String),
        sa.column("is_system", sa.Boolean),
    )
    role_permissions = sa.table(
        "role_permissions", sa.column("role_id", sa.Uuid), sa.column("permission_id", sa.Uuid)
    )

    perm_ids = {key: uuid.uuid4() for key in PERMISSIONS}
    op.bulk_insert(
        permissions, [{"id": perm_ids[k], "key": k, "description": d} for k, d in PERMISSIONS.items()]
    )

    role_rows, link_rows = [], []
    for key, (name, perms) in SYSTEM_ROLES.items():
        rid = uuid.uuid4()
        role_rows.append({"id": rid, "organization_id": None, "key": key, "name": name, "is_system": True})
        link_rows.extend({"role_id": rid, "permission_id": perm_ids[p]} for p in perms)
    op.bulk_insert(roles, role_rows)
    op.bulk_insert(role_permissions, link_rows)
