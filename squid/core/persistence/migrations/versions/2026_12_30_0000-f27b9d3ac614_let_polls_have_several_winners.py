"""Let a multiple-choice poll have several winners.

Revision ID: f27b9d3ac614
Revises: d81c4f6a2e93
Create Date: 2026-12-30 00:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f27b9d3ac614"
down_revision: str | Sequence[str] | None = "d81c4f6a2e93"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# Set to True only if the previous release can still read and write this schema.
compatible_with_parent = True

_CHECK = "generic_vote_sessions_winner_count_check"


def upgrade() -> None:
    op.add_column(
        "generic_vote_sessions",
        sa.Column(
            "winner_count",
            sa.Integer(),
            server_default=sa.text("1"),
            nullable=False,
            comment="How many options win, more if the last place is tied. Only a multiple-choice poll has several.",
        ),
    )
    op.create_check_constraint(
        _CHECK, "generic_vote_sessions", "winner_count = 1 OR (winner_count > 1 AND multiple_choice)"
    )


def downgrade() -> None:
    op.drop_constraint(_CHECK, "generic_vote_sessions", type_="check")
    op.drop_column("generic_vote_sessions", "winner_count")
