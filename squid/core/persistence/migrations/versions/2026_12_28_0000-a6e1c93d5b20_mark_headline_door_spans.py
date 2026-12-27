"""Mark the range records that a door's page shows.

Revision ID: a6e1c93d5b20
Revises: f3b8d61c7e29
Create Date: 2026-12-28 00:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a6e1c93d5b20"
down_revision: str | Sequence[str] | None = "f3b8d61c7e29"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# Set to True only if the previous release can still read and write this schema.
compatible_with_parent = True


def upgrade() -> None:
    """Add the flag unset; the next door publication sets it for builds that have none."""
    op.add_column(
        "door_span_holders",
        sa.Column(
            "headline",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
            comment="Whether no other record the build wins implies this one, as on its page.",
        ),
    )


def downgrade() -> None:
    op.drop_column("door_span_holders", "headline")
