"""Store what a video link's host says about it."""

import sqlalchemy as sa
from alembic import op

revision = "8d2b5f7c1e04"
down_revision = "4f1c8a6d3b92"
branch_labels = None
depends_on = None

OLD_COMMENT = "A bounded copy of an image retained for the lifetime of its source link."


def upgrade() -> None:
    op.add_column(
        "build_image_mirrors",
        sa.Column("video_url", sa.Text(), comment="The video's own page, which a short link hides."),
    )
    op.add_column("build_image_mirrors", sa.Column("video_title", sa.Text()))
    op.add_column("build_image_mirrors", sa.Column("cover_url", sa.Text()))
    op.create_table_comment(
        "build_image_mirrors",
        "A bounded copy of a linked image, or what a linked video's host says about it, kept as long as the link.",
        existing_comment=OLD_COMMENT,
    )


def downgrade() -> None:
    op.create_table_comment("build_image_mirrors", OLD_COMMENT)
    op.execute("DELETE FROM build_image_mirrors WHERE video_url IS NOT NULL")
    for column in ("cover_url", "video_title", "video_url"):
        op.drop_column("build_image_mirrors", column)
