"""Drop the unused table of seeded restriction values.

Record categories take their limits from the values builds have, so nothing ever read this table.
The upgrade stops if someone added rows by hand.

Revision ID: b7c3e18d5a94
Revises: 9d2e5b7f40a6
Create Date: 2026-12-30 09:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b7c3e18d5a94"
down_revision: str | Sequence[str] | None = "9d2e5b7f40a6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# Set to True only if the previous release can still read and write this schema.
compatible_with_parent = True


def upgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM public.tag_record_thresholds) THEN
                RAISE EXCEPTION 'tag_record_thresholds has rows; review and delete them before upgrading';
            END IF;
        END
        $$
        """
    )
    op.drop_table("tag_record_thresholds")


def downgrade() -> None:
    op.create_table(
        "tag_record_thresholds",
        sa.Column("tag_id", sa.BigInteger(), nullable=False),
        sa.Column("value_type", sa.Text(), nullable=False),
        sa.Column("numeric_value", sa.Numeric(), nullable=False),
        sa.Column("display_order", sa.Integer(), nullable=False),
        sa.CheckConstraint("value_type = 'numeric'", name="tag_record_thresholds_numeric_check"),
        sa.ForeignKeyConstraint(
            ["tag_id", "value_type"],
            ["tag_definitions.id", "tag_definitions.value_type"],
            name="tag_record_thresholds_definition_value_fkey",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("tag_id", "numeric_value", name="tag_record_thresholds_pkey"),
        comment="A staff-seeded eager threshold for a parameterized restriction.",
    )
