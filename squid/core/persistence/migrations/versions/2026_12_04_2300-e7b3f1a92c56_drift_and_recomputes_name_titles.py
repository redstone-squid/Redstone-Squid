"""Name titles in backstop drift and record recompute requests.

Drift rows and record recompute requests named a version-scoped record. They now
name its title, which keeps its all-time record's ID or else its lowest, and drift
keeps the release in `version_id`. Requests that now name one title merge into the
oldest.
"""

from alembic import op

revision = "e7b3f1a92c56"
down_revision = "d4a8c2e61b9f"
branch_labels = None
depends_on = None

_TITLE_OF_R = """(
    SELECT t.id FROM record_titles t
    WHERE t.build_kind = r.build_kind AND t.category_key = r.category_key AND t.base_title = r.base_title
    ORDER BY t.version_id IS NOT NULL, t.id
    LIMIT 1
)"""


def upgrade() -> None:
    op.execute(
        "ALTER TABLE record_drift ADD COLUMN version_id smallint "
        "CONSTRAINT record_drift_version_id_fkey REFERENCES versions (id) ON DELETE CASCADE"
    )
    op.execute("COMMENT ON COLUMN record_drift.version_id IS 'The release that differed; null for all-time.'")
    op.execute(
        "COMMENT ON TABLE record_drift IS "
        "'A title''s scope a backstop recompute changed although no queued change explained it.'"
    )
    op.execute(
        f"""
        UPDATE record_drift d SET title_id = {_TITLE_OF_R}, version_id = r.version_id
        FROM record_titles r WHERE r.id = d.title_id
        """
    )
    op.execute(
        f"""
        DELETE FROM record_recompute_queue q USING (
            SELECT q.id, row_number() OVER (PARTITION BY {_TITLE_OF_R} ORDER BY q.id) AS n
            FROM record_recompute_queue q JOIN record_titles r ON r.id = q.title_id
        ) ranked
        WHERE q.id = ranked.id AND ranked.n > 1
        """
    )
    op.execute(
        f"""
        UPDATE record_recompute_queue q
        SET title_id = {_TITLE_OF_R}, scope_key = q.build_kind || ':record:' || {_TITLE_OF_R}
        FROM record_titles r WHERE r.id = q.title_id
        """
    )


def downgrade() -> None:
    op.execute("ALTER TABLE record_drift DROP COLUMN version_id")
    op.execute(
        "COMMENT ON TABLE record_drift IS "
        "'A record a backstop recompute changed although no queued change explained it.'"
    )
