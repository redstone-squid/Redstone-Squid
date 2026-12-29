"""Store the language for an account's Discord DMs.

Revision ID: e07a4c91d3b8
Revises: b61f3c08d7ae
Create Date: 2026-12-29 15:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e07a4c91d3b8"
down_revision: str | Sequence[str] | None = "b61f3c08d7ae"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# Set to True only if the previous release can still read and write this schema.
compatible_with_parent = True


def upgrade() -> None:
    op.add_column(
        "notification_profiles",
        sa.Column(
            "dm_locale",
            sa.Text(),
            nullable=True,
            comment="Language of the user's Discord client when they last used the bot. Kept only while DMs are on.",
        ),
    )


def downgrade() -> None:
    op.drop_column("notification_profiles", "dm_locale")
