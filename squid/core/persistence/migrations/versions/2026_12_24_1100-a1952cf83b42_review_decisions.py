"""Retain review times, settlement batches and tag mapping results."""

import sqlalchemy as sa
from alembic import op

revision = "a1952cf83b42"
down_revision = "b67c32a82194"
branch_labels = None
depends_on = None

_COLUMNS = (
    ("catalogue_reports", "resolution_id", sa.UUID()),
    ("build_version_reports", "settlement_id", sa.UUID()),
    ("build_version_reports", "settlement", sa.Text()),
    ("build_version_reports", "settled_at", sa.DateTime(timezone=True)),
    ("vote_sessions", "closed_at", sa.DateTime(timezone=True)),
    ("submission_revision_proposals", "applied_at", sa.DateTime(timezone=True)),
)


def upgrade() -> None:
    for table, name, kind in _COLUMNS:
        op.add_column(table, sa.Column(name, kind))
    op.create_table(
        "tag_review_actions",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("reviewer_id", sa.Integer, sa.ForeignKey("accounts.id", ondelete="SET NULL")),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("action", sa.Text, nullable=False),
        sa.Column("target", sa.Text),
        sa.Column("mapped", sa.ARRAY(sa.BigInteger), nullable=False),
        sa.Column("failed", sa.ARRAY(sa.BigInteger), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("tag_review_actions")
    for table, name, _ in reversed(_COLUMNS):
        op.drop_column(table, name)
