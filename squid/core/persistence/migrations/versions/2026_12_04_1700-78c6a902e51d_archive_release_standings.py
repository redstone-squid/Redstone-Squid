"""Preserve published standings separately from reconstructed holder periods."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "78c6a902e51d"
down_revision = "2c8f5a1e6d03"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "record_timeline_publications",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "title_id", sa.BigInteger(), sa.ForeignKey("record_timeline_titles.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column("run_id", sa.BigInteger(), sa.ForeignKey("record_computation_runs.id", ondelete="RESTRICT")),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "record_timeline_publications_title_time_idx",
        "record_timeline_publications",
        ["title_id", "published_at", "id"],
    )
    op.create_table(
        "record_timeline_published_outcomes",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "publication_id",
            sa.BigInteger(),
            sa.ForeignKey("record_timeline_publications.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("outcome_id", sa.BigInteger(), sa.ForeignKey("record_timeline_outcomes.id"), nullable=False),
        sa.Column("releases", postgresql.INT4MULTIRANGE(), nullable=False),
        sa.CheckConstraint("NOT isempty(releases)", name="record_timeline_published_outcomes_releases"),
    )
    op.create_index(
        "record_timeline_published_outcomes_outcome_idx", "record_timeline_published_outcomes", ["outcome_id"]
    )
    op.create_index(
        "ix_record_timeline_published_outcomes_publication_id", "record_timeline_published_outcomes", ["publication_id"]
    )
    op.execute(
        """
        WITH baseline AS (
            INSERT INTO record_timeline_publications (title_id, published_at)
            SELECT DISTINCT title_id, now() FROM record_timeline_current
            RETURNING id, title_id
        )
        INSERT INTO record_timeline_published_outcomes (publication_id, outcome_id, releases)
        SELECT b.id, c.outcome_id, c.releases
        FROM baseline b JOIN record_timeline_current c ON c.title_id = b.title_id
        """
    )
    for table in ("record_timeline_publications", "record_timeline_published_outcomes"):
        op.execute(
            f"""
            CREATE TRIGGER reject_mutation
            BEFORE UPDATE OR DELETE OR TRUNCATE ON public.{table}
            FOR EACH STATEMENT
            EXECUTE FUNCTION public.reject_title_ledger_mutation()
            """
        )


def downgrade() -> None:
    op.drop_table("record_timeline_published_outcomes")
    op.drop_table("record_timeline_publications")
