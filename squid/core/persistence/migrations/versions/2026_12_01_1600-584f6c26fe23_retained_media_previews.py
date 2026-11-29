"""Track generated previews for retained build media."""

import sqlalchemy as sa
from alembic import op

revision = "584f6c26fe23"
down_revision = "19b373dcfd86"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "retained_image_previews",
        sa.Column("artifact_id", sa.BigInteger(), primary_key=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("retry_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("square_content", sa.LargeBinary()),
        sa.Column("medium_content", sa.LargeBinary()),
        sa.ForeignKeyConstraint(
            ["artifact_id"],
            ["media_artifacts.id"],
            name="retained_image_previews_artifact_id_fkey",
            ondelete="CASCADE",
        ),
        comment="Bounded WebP previews and retry state for a retained image output.",
    )
    op.execute("""
        CREATE VIEW public.build_retained_media AS
        SELECT DISTINCT b.id AS build_id, b.submission_status, a.id AS artifact_id, a.upload_id,
            a.content_type, a.width, a.height, p.medium_content IS NOT NULL AS preview_ready
        FROM builds b
        JOIN submission_finalization_results f ON f.build_id = b.id
        JOIN submission_receipt_media r ON r.job_id = f.job_id
        JOIN media_uploads u ON u.id = r.upload_id AND u.draft_id = b.source_submission_draft_id
        JOIN media_artifacts a ON a.upload_id = u.id
        JOIN media_artifact_objects o ON o.object_key = a.object_key
        LEFT JOIN retained_image_previews p ON p.artifact_id = a.id
        WHERE a.role = 'output' AND o.deleted_at IS NULL
    """)
    op.execute("""
        CREATE OR REPLACE VIEW public.build_retained_image_previews AS
        SELECT DISTINCT ON (build_id) build_id, upload_id, width, height, preview_ready
        FROM public.build_retained_media
        WHERE submission_status = 1
            AND content_type IN ('image/png', 'image/apng', 'image/jpeg', 'image/gif', 'image/webp')
        ORDER BY build_id, artifact_id
    """)


def downgrade() -> None:
    op.execute("DROP VIEW public.build_retained_image_previews")
    op.execute("DROP VIEW public.build_retained_media")
    op.drop_table("retained_image_previews")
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
