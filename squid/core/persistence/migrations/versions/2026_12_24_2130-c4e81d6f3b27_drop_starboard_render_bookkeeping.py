"""Drop starboard entry columns that nothing has written since posts moved to discord_posts."""

import sqlalchemy as sa
from alembic import op

revision = "c4e81d6f3b27"
down_revision = "b3d7f0a2c918"
branch_labels = None
depends_on = None

OLD_COMMENT = "Current vote totals and rendering bookkeeping for one source message on one starboard."


def upgrade() -> None:
    for column in ("last_rendered_score", "first_posted_at", "updated_at"):
        op.drop_column("starboard_entries", column)
    op.create_table_comment(
        "starboard_entries",
        "Current vote totals for one source message on one starboard.",
        existing_comment=OLD_COMMENT,
    )


def downgrade() -> None:
    op.create_table_comment("starboard_entries", OLD_COMMENT)
    op.add_column("starboard_entries", sa.Column("last_rendered_score", sa.Float()))
    op.add_column("starboard_entries", sa.Column("first_posted_at", sa.DateTime(timezone=True)))
    op.add_column("starboard_entries", sa.Column("updated_at", sa.DateTime(timezone=True)))
