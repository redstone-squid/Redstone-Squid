"""Identify description cleanup reports and deduplicate them by build revision."""

import sqlalchemy as sa
from alembic import op

revision = "434d199607c8"
down_revision = "6ba99854d57a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("catalogue_reports", sa.Column("cleanup_revision", sa.BigInteger(), nullable=True))
    op.create_check_constraint(
        "catalogue_reports_cleanup_revision_check",
        "catalogue_reports",
        "cleanup_revision IS NULL OR (cleanup_revision > 0 AND kind = 'incorrect_data' AND reporter_id IS NULL)",
    )
    op.create_index(
        "catalogue_reports_cleanup_revision_key",
        "catalogue_reports",
        ["build_id", "cleanup_revision"],
        unique=True,
        postgresql_where=sa.text("cleanup_revision IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("catalogue_reports_cleanup_revision_key", table_name="catalogue_reports")
    op.drop_constraint("catalogue_reports_cleanup_revision_check", "catalogue_reports", type_="check")
    op.drop_column("catalogue_reports", "cleanup_revision")
