"""Refresh indexed door titles after changing expansion wording."""

from alembic import op

revision = "6a9412c2d0b1"
down_revision = "b8f43679d205"
branch_labels = None
depends_on = None


def _enqueue() -> None:
    op.execute("""
        SELECT public.upsert_search_projection_requests('build', array_agg(id::text), 'upsert')
        FROM public.builds WHERE category = 'Door'
    """)


def upgrade() -> None:
    _enqueue()


def downgrade() -> None:
    _enqueue()
