"""Sync the message content and record listing revision comments."""

from alembic import op

revision = "f2e4a6b8c0d3"
down_revision = "5d1e7a3c9f20"
branch_labels = None
depends_on = None

_OLD_CONTENT_COMMENT = "Never exposed through the API. Retained for offline build inference and edit views."
_CONTENT_COMMENT = "Retained for build inference and authorized correction review."
_LISTING_COMMENT = "A source table's revision for cached record catalogue reads."


def upgrade() -> None:
    op.alter_column("messages", "content", comment=_CONTENT_COMMENT, existing_comment=_OLD_CONTENT_COMMENT)
    op.create_table_comment("record_listing_revisions", _LISTING_COMMENT)


def downgrade() -> None:
    op.drop_table_comment("record_listing_revisions", existing_comment=_LISTING_COMMENT)
    op.alter_column("messages", "content", comment=_OLD_CONTENT_COMMENT, existing_comment=_CONTENT_COMMENT)
