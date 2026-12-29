"""Let polls carry a description, and count changes to it as edits.

Revision ID: d81c4f6a2e93
Revises: 3c9e58d1f0b7
Create Date: 2026-12-29 23:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d81c4f6a2e93"
down_revision: str | Sequence[str] | None = "3c9e58d1f0b7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# Set to True only if the previous release can still read and write this schema.
compatible_with_parent = False


def upgrade() -> None:
    op.add_column(
        "generic_vote_sessions",
        sa.Column(
            "description",
            sa.Text(),
            server_default=sa.text("''"),
            nullable=False,
            comment="Markdown shown under the question. Empty when the author wrote none.",
        ),
    )
    op.alter_column(
        "generic_vote_sessions",
        "question_edited_at",
        new_column_name="edited_at",
        existing_type=sa.DateTime(timezone=True),
        comment="When the question or description last changed after posting. Earlier wordings are in `review_history`.",
        existing_comment="When the question was last reworded after posting. Earlier wordings are in `review_history`.",
    )


def downgrade() -> None:
    op.alter_column(
        "generic_vote_sessions",
        "edited_at",
        new_column_name="question_edited_at",
        existing_type=sa.DateTime(timezone=True),
        comment="When the question was last reworded after posting. Earlier wordings are in `review_history`.",
        existing_comment="When the question or description last changed after posting. Earlier wordings are in `review_history`.",
    )
    op.drop_column("generic_vote_sessions", "description")
