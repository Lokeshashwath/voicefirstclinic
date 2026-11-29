"""transcript speaker attribution (hands-free mode)

``selected``: a person chose Doctor/Patient speaking (every existing row). ``language``: hands-free mode inferred
the speaker from the detected language. Additive; existing rows default to ``selected``.

Revision ID: 0015
Revises: 0014
Create Date: 2026-11-29 03:49:14.453563+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "transcripts",
        sa.Column("speaker_attribution", sa.String(length=10), server_default="selected", nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_transcripts_speaker_attribution_valid"),
        "transcripts",
        "speaker_attribution IN ('selected', 'language')",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_transcripts_speaker_attribution_valid"), "transcripts", type_="check")
    op.drop_column("transcripts", "speaker_attribution")
