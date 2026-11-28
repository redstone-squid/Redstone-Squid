"""Expose retained images for existing and future approved builds."""

from alembic import op

revision = "18bba6204e5f"
down_revision = "c5e8a1d3f7b2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE VIEW public.build_retained_image_previews AS
        SELECT DISTINCT ON (b.id) b.id AS build_id, a.upload_id, a.width, a.height
        FROM builds b
        JOIN submission_finalization_results f ON f.build_id = b.id
        JOIN submission_receipt_media r ON r.job_id = f.job_id
        JOIN media_uploads u ON u.id = r.upload_id AND u.draft_id = b.source_submission_draft_id
        JOIN media_artifacts a ON a.upload_id = u.id
        JOIN media_artifact_objects o ON o.object_key = a.object_key
        WHERE b.submission_status = 1 AND a.role = 'output' AND o.deleted_at IS NULL
          AND a.content_type IN ('image/png', 'image/apng', 'image/jpeg', 'image/gif', 'image/webp')
        ORDER BY b.id, a.id
    """)


def downgrade() -> None:
    op.execute("DROP VIEW public.build_retained_image_previews")
