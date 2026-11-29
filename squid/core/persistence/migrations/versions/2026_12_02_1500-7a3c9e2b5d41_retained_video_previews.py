"""Preview retained videos when a build has no retained image."""

from alembic import op

revision = "7a3c9e2b5d41"
down_revision = "e62f410ab781"
branch_labels = None
depends_on = None

_IMAGE_TYPES = "('image/png', 'image/apng', 'image/jpeg', 'image/gif', 'image/webp')"


def upgrade() -> None:
    op.rename_table("retained_image_previews", "retained_media_previews")
    op.execute(
        "ALTER TABLE retained_media_previews RENAME CONSTRAINT retained_image_previews_pkey TO retained_media_previews_pkey"
    )
    op.execute(
        "ALTER TABLE retained_media_previews RENAME CONSTRAINT retained_image_previews_artifact_id_fkey "
        "TO retained_media_previews_artifact_id_fkey"
    )
    op.execute(
        "COMMENT ON TABLE retained_media_previews IS 'Bounded WebP previews and retry state for a retained output.'"
    )
    op.execute("DROP VIEW public.build_retained_image_previews")
    # A video can only stand in once its still exists, so images are always usable but videos wait.
    op.execute(f"""
        CREATE VIEW public.build_retained_previews AS
        SELECT DISTINCT ON (build_id) build_id, upload_id, content_type, width, height, preview_ready
        FROM public.build_retained_media
        WHERE submission_status = 1
            AND (content_type IN {_IMAGE_TYPES} OR (content_type LIKE 'video/%' AND preview_ready))
        ORDER BY build_id, content_type LIKE 'video/%', artifact_id
    """)


def downgrade() -> None:
    op.execute("DROP VIEW public.build_retained_previews")
    op.execute(f"""
        CREATE VIEW public.build_retained_image_previews AS
        SELECT DISTINCT ON (build_id) build_id, upload_id, width, height, preview_ready
        FROM public.build_retained_media
        WHERE submission_status = 1 AND content_type IN {_IMAGE_TYPES}
        ORDER BY build_id, artifact_id
    """)
    op.execute(
        "COMMENT ON TABLE retained_media_previews IS 'Bounded WebP previews and retry state for a retained image output.'"
    )
    op.execute(
        "ALTER TABLE retained_media_previews RENAME CONSTRAINT retained_media_previews_artifact_id_fkey "
        "TO retained_image_previews_artifact_id_fkey"
    )
    op.execute(
        "ALTER TABLE retained_media_previews RENAME CONSTRAINT retained_media_previews_pkey TO retained_image_previews_pkey"
    )
    op.rename_table("retained_media_previews", "retained_image_previews")
