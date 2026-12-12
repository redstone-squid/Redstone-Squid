"""Rebuild all-time standings omitted when the per-version tables were dropped."""

from alembic import op

revision = "b9e5d3c7f214"
down_revision = "a8d4e2f61c37"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        INSERT INTO record_recompute_queue (scope_key, build_kind, target, reasons)
        SELECT DISTINCT concat(t.build_kind, ':', 'all-time-repair'), t.build_kind, 'kind', '["all_time_repair"]'::jsonb
        FROM record_timeline_titles t
        WHERE NOT EXISTS (
            SELECT 1 FROM record_timeline_current c WHERE c.title_id = t.id AND c.releases IS NULL
        ) AND (
            EXISTS (SELECT 1 FROM record_timeline_current c WHERE c.title_id = t.id)
            OR EXISTS (
                SELECT 1 FROM record_timeline_published_outcomes o
                WHERE o.releases IS NULL AND o.publication_id = (
                    SELECT p.id FROM record_timeline_publications p
                    WHERE p.title_id = t.id ORDER BY p.published_at DESC, p.id DESC LIMIT 1
                )
            )
        )
        ON CONFLICT (scope_key) DO NOTHING
    """)


def downgrade() -> None:
    op.execute("DELETE FROM record_recompute_queue WHERE scope_key = concat(build_kind, ':', 'all-time-repair')")
