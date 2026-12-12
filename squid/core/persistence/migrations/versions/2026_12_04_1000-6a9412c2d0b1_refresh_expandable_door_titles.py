"""Refresh door titles and standings after changing expansion rules."""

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
    op.execute("""
        INSERT INTO public.record_recompute_queue (scope_key, build_kind, reasons)
        SELECT 'door', 'door', '["expandable_titles"]'::jsonb
        WHERE EXISTS (SELECT 1 FROM public.builds WHERE category = 'Door')
        ON CONFLICT (scope_key) DO UPDATE SET
            enqueued_at = now(), available_at = now(), attempts = 0,
            claimed_at = NULL, claim_token = NULL, last_error = NULL
    """)


def upgrade() -> None:
    _enqueue()


def downgrade() -> None:
    _enqueue()
