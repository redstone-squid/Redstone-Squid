"""Store reports of inaccurate catalogue entries."""

import sqlalchemy as sa
from alembic import op

revision = "a342bae11da8"
down_revision = "584f6c26fe23"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "catalogue_reports",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("target", sa.String(10), nullable=False),
        sa.Column("target_id", sa.BigInteger(), nullable=False),
        sa.Column("reason", sa.String(2000), nullable=False),
        sa.Column("reporter_id", sa.BigInteger(), sa.ForeignKey("accounts.id", ondelete="SET NULL")),
        sa.Column("reviewer_id", sa.BigInteger(), sa.ForeignKey("accounts.id", ondelete="SET NULL")),
        sa.Column("resolved", sa.Boolean(), nullable=False),
        comment="A reported catalogue inaccuracy, retained after review.",
    )
    op.create_index("catalogue_reports_pending_idx", "catalogue_reports", ["resolved", "id"])


def downgrade() -> None:
    op.drop_table("catalogue_reports")
