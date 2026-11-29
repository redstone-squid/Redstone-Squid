"""Preserve catalogue title terms for localized rendering."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "c3ed8d6a214f"
down_revision = "a342bae11da8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("title_definitions", sa.Column("title_parts", JSONB(), nullable=True))
    # A plain door heading can be reconstructed exactly even for a retired revision.
    op.execute(
        """
        UPDATE title_definitions d
        SET title_parts = jsonb_build_array(
            jsonb_build_object('section', 'criterion', 'value', initcap(replace(r.base_title, '_', ' '))),
            jsonb_build_object('section', 'size', 'value', split_part(d.title, ' ', -2)),
            jsonb_build_object('section', 'orientation', 'value', split_part(d.title, ' ', -1))
        )
        FROM record_titles r
        WHERE d.title_id = r.id AND r.build_kind = 'door' AND d.subtitle IS NULL AND d.inline_name = d.title
          AND d.title ~ ('^' || initcap(replace(r.base_title, '_', ' ')) || ' [0-9]+x[0-9]+(x[0-9]+)? (Door|Skydoor|Trapdoor)$')
        """
    )
    op.execute(
        """
        INSERT INTO record_recompute_queue (scope_key, build_kind, reasons)
        SELECT 'localized_titles:' || kind, kind, '["localized_titles"]'::jsonb
        FROM (SELECT DISTINCT build_kind AS kind FROM record_titles WHERE build_kind IN ('door', 'extender')) kinds
        ON CONFLICT (scope_key) DO NOTHING
        """
    )
    op.execute(
        """
        SELECT public.upsert_search_projection_requests('build', ARRAY(SELECT id::text FROM builds), 'upsert');
        """
    )
    op.execute(
        """
        SELECT public.upsert_search_projection_requests(
            'record', ARRAY(SELECT 'record:' || id::text FROM record_titles), 'upsert')
        """
    )


def downgrade() -> None:
    op.drop_column("title_definitions", "title_parts")
