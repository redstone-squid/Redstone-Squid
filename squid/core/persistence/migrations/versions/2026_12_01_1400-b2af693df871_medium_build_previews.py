"""Generate medium previews for existing and newly mirrored images."""

import sqlalchemy as sa
from alembic import op

revision = "b2af693df871"
down_revision = "05019e0de5be"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("build_image_mirrors", sa.Column("medium_url", sa.Text()))
    op.add_column("build_image_mirrors", sa.Column("medium_content", sa.LargeBinary()))
    op.execute("""
        UPDATE build_image_mirrors SET thumbnail_attempts = 0, thumbnail_retry_at = NULL
        WHERE thumbnail_content IS NOT NULL
    """)


def downgrade() -> None:
    op.drop_column("build_image_mirrors", "medium_content")
    op.drop_column("build_image_mirrors", "medium_url")
