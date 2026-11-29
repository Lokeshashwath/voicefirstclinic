"""patient:merge permission for organization administrators

Revision ID: 0014
Revises: 0013
Create Date: 2026-11-29 10:00:00+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "INSERT INTO permissions (id, key, description) "
        "VALUES (gen_random_uuid(), 'patient:merge', 'Merge duplicate patient records') "
        "ON CONFLICT (key) DO NOTHING"
    )
    op.execute(
        "INSERT INTO role_permissions (role_id, permission_id) "
        "SELECT r.id, p.id FROM roles r, permissions p "
        "WHERE r.is_system AND r.organization_id IS NULL AND r.key IN ('org_admin', 'super_admin') "
        "AND p.key = 'patient:merge' ON CONFLICT DO NOTHING"
    )


def downgrade() -> None:
    op.execute("DELETE FROM permissions WHERE key = 'patient:merge'")  # role links cascade
