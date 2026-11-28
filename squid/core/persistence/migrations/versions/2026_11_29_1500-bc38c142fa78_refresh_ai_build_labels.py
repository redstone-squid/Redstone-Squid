"""Refresh indexed build labels for AI-assisted submissions."""

from alembic import op

revision = "bc38c142fa78"
down_revision = "49ea36b7c112"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        SELECT public.upsert_search_projection_request('build', id::text, 'upsert')
        FROM public.builds WHERE ai_generated ORDER BY id
    """)


def downgrade() -> None:
    pass
