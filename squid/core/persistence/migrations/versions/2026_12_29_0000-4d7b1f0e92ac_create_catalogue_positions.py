"""Keep where expired catalogue screens were.

Revision ID: 4d7b1f0e92ac
Revises: c5d2e8f41a73
Create Date: 2026-12-29 00:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "4d7b1f0e92ac"
down_revision: str | Sequence[str] | None = "c5d2e8f41a73"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# Set to True only if the previous release can still read and write this schema.
compatible_with_parent = True


def upgrade() -> None:
    op.create_table(
        "catalogue_positions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("position", JSONB(), nullable=False),
        sa.Column("saved_at", sa.DateTime(timezone=True), nullable=False),
        comment="Where an expired catalogue screen was, for its Continue button. Kept for a week.",
    )
    op.create_index("catalogue_positions_saved_at_idx", "catalogue_positions", ["saved_at"])


def downgrade() -> None:
    op.drop_table("catalogue_positions")
