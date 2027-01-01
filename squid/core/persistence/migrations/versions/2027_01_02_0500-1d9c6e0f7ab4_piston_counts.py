"""Keep how many pistons a flying machine has."""

import sqlalchemy as sa
from alembic import op

revision = "1d9c6e0f7ab4"
down_revision = "e83b5d07a1c4"
branch_labels = None
depends_on = None
compatible_with_parent = True


def upgrade() -> None:
    # `scripts/remeasure_flying_machines.py` fills it in once the new tags are synced.
    op.add_column(
        "flying_machines",
        sa.Column(
            "piston_count",
            sa.Integer(),
            nullable=True,
            comment="Normal and sticky pistons in the primary schematic. Null when its blocks are not all known.",
        ),
    )


def downgrade() -> None:
    op.drop_column("flying_machines", "piston_count")
