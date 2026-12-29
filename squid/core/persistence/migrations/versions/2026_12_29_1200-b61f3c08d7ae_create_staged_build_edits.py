"""Keep changes staged in build editors.

Revision ID: b61f3c08d7ae
Revises: 4d7b1f0e92ac
Create Date: 2026-12-29 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "b61f3c08d7ae"
down_revision: str | Sequence[str] | None = "4d7b1f0e92ac"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# Set to True only if the previous release can still read and write this schema.
compatible_with_parent = True


def upgrade() -> None:
    op.create_table(
        "staged_build_edits",
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("build_id", sa.BigInteger(), sa.ForeignKey("builds.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("answers", JSONB(), nullable=False),
        sa.Column("saved_at", sa.DateTime(timezone=True), nullable=False),
        comment="Unsaved changes from a build editor, restored when its owner reopens it. Kept for a week.",
    )
    op.create_index("staged_build_edits_build_id_idx", "staged_build_edits", ["build_id"])
    op.create_index("staged_build_edits_saved_at_idx", "staged_build_edits", ["saved_at"])


def downgrade() -> None:
    op.drop_table("staged_build_edits")
