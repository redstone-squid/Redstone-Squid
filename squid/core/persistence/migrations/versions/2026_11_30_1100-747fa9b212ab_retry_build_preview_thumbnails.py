"""Retry missing previews after enabling FFmpeg command compilation in the worker."""

from alembic import op

revision = "747fa9b212ab"
down_revision = "b5d17e2c9a43"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        UPDATE build_image_mirrors SET thumbnail_attempts = 0, thumbnail_retry_at = NULL
        WHERE thumbnail_content IS NULL AND thumbnail_attempts >= 3
    """)


def downgrade() -> None:
    pass
