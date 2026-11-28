"""Allow catalogue readers to choose a baseline restriction."""

from alembic import op

revision = "e72ab1de0439"
down_revision = "bc38c142fa78"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE runtime_settings ADD COLUMN title_baseline bigint NOT NULL DEFAULT 0")
    op.execute("ALTER TABLE accounts ADD COLUMN title_baseline bigint")
    op.execute("CREATE TABLE discord_title_preferences (discord_id bigint PRIMARY KEY, title_baseline bigint NOT NULL)")
    op.execute(
        "COMMENT ON TABLE discord_title_preferences IS 'Title preference for a Discord identity without a linked account.'"
    )


def downgrade() -> None:
    op.drop_table("discord_title_preferences")
    op.drop_column("accounts", "title_baseline")
    op.drop_column("runtime_settings", "title_baseline")
