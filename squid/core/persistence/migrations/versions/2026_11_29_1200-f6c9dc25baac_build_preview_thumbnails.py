"""Store small WebP previews of public build links."""

import sqlalchemy as sa
from alembic import op

revision = "f6c9dc25baac"
down_revision = "e3b7c9d2a4f6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "build_image_mirrors", sa.Column("thumbnail_attempts", sa.Integer(), server_default="0", nullable=False)
    )
    op.add_column("build_image_mirrors", sa.Column("thumbnail_retry_at", sa.DateTime(timezone=True)))
    op.add_column("build_image_mirrors", sa.Column("thumbnail_url", sa.Text()))
    op.add_column("build_image_mirrors", sa.Column("thumbnail_content", sa.LargeBinary()))


def downgrade() -> None:
    for column in ("thumbnail_content", "thumbnail_url", "thumbnail_retry_at", "thumbnail_attempts"):
        op.drop_column("build_image_mirrors", column)
