"""Record creator confirmation of a variation's source at one reviewed revision."""

import sqlalchemy as sa
from alembic import op

revision = "8fa7d1bb2603"
down_revision = "2bc490f14a63"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "build_lineage_confirmations",
        sa.Column(
            "build_id",
            sa.BigInteger(),
            sa.ForeignKey("builds.id", ondelete="CASCADE"),
            primary_key=True,
            autoincrement=False,
        ),
        sa.Column("revision", sa.BigInteger(), nullable=False),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("accounts.id", ondelete="SET NULL")),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        comment="A credited creator confirmed the source and change note on this build revision.",
    )
    op.create_index("build_lineage_confirmations_account_idx", "build_lineage_confirmations", ["account_id"])


def downgrade() -> None:
    op.drop_table("build_lineage_confirmations")
