"""Store the titles a build holds without holding a broader one.

A full rebuild of each kind fills the table.
"""

import sqlalchemy as sa
from alembic import op

revision = "3c9e1f7a5b24"
down_revision = "7ba25dc3e094"
branch_labels = None
depends_on = None
compatible_with_parent = True


def upgrade() -> None:
    op.create_table(
        "record_headlines",
        sa.Column("build_id", sa.BigInteger(), nullable=False),
        sa.Column("title_id", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(["title_id"], ["record_timeline_titles.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("build_id", "title_id"),
        comment="Titles a build holds now without holding a broader one, in some scope.",
    )
    op.create_index(op.f("ix_record_headlines_title_id"), "record_headlines", ["title_id"])
    op.execute(
        """
        INSERT INTO record_recompute_queue (scope_key, build_kind, reasons)
        SELECT DISTINCT build_kind, build_kind, '["headline_records"]'::jsonb FROM record_timeline_titles
        ON CONFLICT (scope_key) DO UPDATE SET
            enqueued_at = now(), available_at = now(), claimed_at = NULL, claim_token = NULL
        """
    )


def downgrade() -> None:
    op.drop_table("record_headlines")
