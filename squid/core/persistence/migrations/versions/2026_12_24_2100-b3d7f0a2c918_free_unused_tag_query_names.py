"""Let a new tag proposal reuse the query name of one that was rejected or withdrawn."""

from alembic import op

revision = "b3d7f0a2c918"
down_revision = "c58a0e7d31b4"
branch_labels = None
depends_on = None
compatible_with_parent = True


def upgrade() -> None:
    op.drop_constraint("tag_definitions_query_name_key", "tag_definitions", type_="unique")
    op.execute(
        "CREATE UNIQUE INDEX tag_definitions_query_name_key ON tag_definitions (query_name) "
        "WHERE moderation_status <> 'rejected' AND NOT withdrawn"
    )


def downgrade() -> None:
    """Fails while a rejected or withdrawn proposal shares its name with a later one."""
    op.drop_index("tag_definitions_query_name_key", table_name="tag_definitions")
    op.create_unique_constraint("tag_definitions_query_name_key", "tag_definitions", ["query_name"])
