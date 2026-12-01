"""Refresh indexed records with their concrete release labels."""

from alembic import op

revision = "b8f43679d205"
down_revision = "d7153b4e29a0"
branch_labels = None
depends_on = None


def _enqueue() -> None:
    op.execute("""
        SELECT public.upsert_search_projection_requests('record', array_agg('record:' || id::text), 'upsert')
        FROM public.record_titles
        WHERE EXISTS (SELECT 1 FROM public.title_results WHERE title_id = record_titles.id)
           OR retired_at IS NOT NULL
    """)


def upgrade() -> None:
    _enqueue()


def downgrade() -> None:
    _enqueue()
