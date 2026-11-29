"""transcript clean text (natural speech tidied: fillers and stumbles out, checked in code)

Additive: two nullable columns. ``text`` (the line as heard) is never changed; ``clean_text`` sits beside it.

Revision ID: 0016
Revises: 0015
Create Date: 2026-11-29 17:00:00.000000+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("transcripts", sa.Column("clean_text", sa.Text(), nullable=True))
    op.add_column("transcripts", sa.Column("clean_meta", postgresql.JSONB(astext_type=sa.Text()), nullable=True))


def downgrade() -> None:
    op.drop_column("transcripts", "clean_meta")
    op.drop_column("transcripts", "clean_text")
