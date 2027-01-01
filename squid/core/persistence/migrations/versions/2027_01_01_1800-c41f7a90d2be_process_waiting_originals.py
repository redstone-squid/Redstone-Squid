"""Process an unsorted original once, before anyone reviews it, and show shared files on the builds they published with."""

from alembic import op

revision = "c41f7a90d2be"
down_revision = "5b8e2c94d7f1"
branch_labels = None
depends_on = None
# An older worker cannot claim an upload without a draft. Roll back only once none is pending.
compatible_with_parent = True


def upgrade() -> None:
    op.execute("""
        ALTER TABLE media_uploads ALTER COLUMN draft_id DROP NOT NULL,
            ADD CONSTRAINT media_uploads_original_kept
            CHECK (draft_id IS NOT NULL OR (attachment_id IS NOT NULL AND raw_deleted_at IS NOT NULL))
    """)
    op.execute("""
        COMMENT ON COLUMN media_uploads.draft_id IS 'Null for an original processed once for every build that may show it.

The worker reads it in place, so raw_deleted_at is set from the start to keep cleanup away.'
    """)
    op.execute("CREATE UNIQUE INDEX media_uploads_original_key ON media_uploads (attachment_id) WHERE draft_id IS NULL")
    _replace_view("JOIN submission_finalization_jobs j ON j.id = f.job_id", "j.draft_id")


def downgrade() -> None:
    _replace_view("JOIN media_uploads u ON u.id = r.upload_id", "u.draft_id")
    # Files published from a shared original keep it, so this fails while any build uses one.
    op.execute("DELETE FROM media_uploads WHERE draft_id IS NULL")
    op.execute("DROP INDEX media_uploads_original_key")
    op.execute("COMMENT ON COLUMN media_uploads.draft_id IS NULL")
    op.execute("""
        ALTER TABLE media_uploads DROP CONSTRAINT media_uploads_original_kept, ALTER COLUMN draft_id SET NOT NULL
    """)


def _replace_view(source: str, draft: str) -> None:
    """Choose what ties a submission's files to the build. Files of edits still in review must not show."""
    op.execute(f"""
        CREATE OR REPLACE VIEW build_retained_media AS
        SELECT DISTINCT b.id AS build_id, b.submission_status, a.id AS artifact_id, a.upload_id, a.content_type,
            a.width, a.height, p.medium_content IS NOT NULL AS preview_ready
        FROM builds b
        JOIN LATERAL (
            SELECT r.upload_id
            FROM submission_finalization_results f
            JOIN submission_receipt_media r USING (job_id)
            {source}
            WHERE f.build_id = b.id AND {draft} = b.source_submission_draft_id AND b.retained_media_ids IS NULL
            UNION ALL
            SELECT unnest(b.retained_media_ids) AS upload_id
        ) chosen ON true
        JOIN media_artifacts a ON a.upload_id = chosen.upload_id
        JOIN media_artifact_objects o ON o.object_key = a.object_key
        LEFT JOIN retained_media_previews p ON p.artifact_id = a.id
        WHERE a.role = 'output' AND o.deleted_at IS NULL
    """)
