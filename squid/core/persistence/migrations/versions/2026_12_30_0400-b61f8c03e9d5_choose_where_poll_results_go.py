"""Let a poll's author choose where its result is announced.

Revision ID: b61f8c03e9d5
Revises: a94d27e61bf8
Create Date: 2026-12-30 04:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b61f8c03e9d5"
down_revision: str | Sequence[str] | None = "a94d27e61bf8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# Set to True only if the previous release can still read and write this schema.
compatible_with_parent = True


def upgrade() -> None:
    op.add_column(
        "generic_vote_sessions",
        sa.Column(
            "announce_in_channels",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
            comment="Whether closing the poll posts its result beside the poll's cards.",
        ),
    )
    op.add_column(
        "generic_vote_sessions",
        sa.Column(
            "announcement_channel_id",
            sa.BigInteger(),
            comment="A channel in the publication guild for the result, instead of the one the poll was posted in.",
        ),
    )
    op.add_column(
        "generic_vote_sessions",
        sa.Column(
            "announce_to_author",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
            comment="Whether closing the poll sends its result to the author by direct message.",
        ),
    )


def downgrade() -> None:
    op.drop_column("generic_vote_sessions", "announce_to_author")
    op.drop_column("generic_vote_sessions", "announcement_channel_id")
    op.drop_column("generic_vote_sessions", "announce_in_channels")
