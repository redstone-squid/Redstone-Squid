"""Record why voters deny a build review."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY

revision = "5c0e9ab7d214"
down_revision = "a84cb3d12f76"
branch_labels = None
depends_on = None
compatible_with_parent = True


def upgrade() -> None:
    op.add_column(
        "votes",
        sa.Column(
            "reasons",
            ARRAY(sa.Text),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
            comment="Codes of the reasons the voter gave for denying a build review.",
        ),
    )


def downgrade() -> None:
    op.drop_column("votes", "reasons")
