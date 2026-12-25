"""Reindex expandable doors so search results know the openings their titles leave out.

Stored title parts now carry those formulas in place of a "see opening formulas" term.
"""

from alembic import op

revision = "e4b7d2a16c08"
down_revision = "8c2f6a0d9e15"
branch_labels = None
depends_on = None
compatible_with_parent = True


def upgrade() -> None:
    op.execute("""
        SELECT public.upsert_search_projection_requests(
            'build', ARRAY(SELECT build_id::text FROM public.doors WHERE parameterization IS NOT NULL), 'upsert'
        )
    """)


def downgrade() -> None:
    """The previous release reindexes nothing; its documents only lose the added formulas."""
