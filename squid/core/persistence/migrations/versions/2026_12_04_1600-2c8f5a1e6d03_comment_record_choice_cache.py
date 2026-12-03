"""Add the record_choice_cache table comment its model declares."""

from alembic import op

revision = "2c8f5a1e6d03"
down_revision = "7d41e0c2a9b6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table_comment("record_choice_cache", "The count payloads for the default all-time door listings.")


def downgrade() -> None:
    op.drop_table_comment("record_choice_cache")
