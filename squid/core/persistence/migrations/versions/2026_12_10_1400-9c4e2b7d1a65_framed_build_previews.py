"""Regenerate build previews with trimmed borders, smart crops, and 8:5 mediums."""

import sqlalchemy as sa
from alembic import op

revision = "9c4e2b7d1a65"
down_revision = "f2e4a6b8c0d3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in ("build_image_mirrors", "retained_media_previews"):
        op.add_column(table, sa.Column("preview_version", sa.SmallInteger(), server_default="0", nullable=False))
    # Existing previews stay served until the worker replaces them.
    op.execute("""
        UPDATE build_image_mirrors SET thumbnail_attempts = 0, thumbnail_retry_at = NULL
        WHERE medium_content IS NOT NULL
    """)
    op.execute("UPDATE retained_media_previews SET attempts = 0, retry_at = now() WHERE medium_content IS NOT NULL")


def downgrade() -> None:
    for table in ("build_image_mirrors", "retained_media_previews"):
        op.drop_column(table, "preview_version")
