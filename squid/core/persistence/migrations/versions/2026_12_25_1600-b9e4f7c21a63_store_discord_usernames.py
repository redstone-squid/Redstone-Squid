"""Store the username behind each linked Discord identity."""

import sqlalchemy as sa
from alembic import op

revision = "b9e4f7c21a63"
down_revision = "a7d3c9e05b24"
branch_labels = None
depends_on = None
compatible_with_parent = True


def upgrade() -> None:
    op.add_column(
        "account_identities",
        sa.Column(
            "username",
            sa.Text,
            nullable=True,
            comment="Discord username, shown only to staff and the account's owner.",
        ),
    )


def downgrade() -> None:
    op.drop_column("account_identities", "username")
