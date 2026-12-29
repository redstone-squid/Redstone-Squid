"""Record when a posted poll's question was reworded.

Revision ID: b4d07c19e5a2
Revises: 6e2f9a7c41d8
Create Date: 2026-12-29 21:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b4d07c19e5a2"
down_revision: str | Sequence[str] | None = "6e2f9a7c41d8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# Set to True only if the previous release can still read and write this schema.
compatible_with_parent = True


def upgrade() -> None:
    op.add_column(
        "generic_vote_sessions",
        sa.Column(
            "question_edited_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="When the question was last reworded after posting. Earlier wordings are in `review_history`.",
        ),
    )


def downgrade() -> None:
    op.drop_column("generic_vote_sessions", "question_edited_at")
