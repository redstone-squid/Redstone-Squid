"""Retain the initial poll destination across a Discord process restart."""

from alembic import op

revision = "c8bff7d32a61"
down_revision = "d4f8a11e72b3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""ALTER TABLE generic_vote_sessions
        ADD COLUMN publication_channel_id bigint,
        ADD COLUMN publication_guild_id bigint,
        ADD CONSTRAINT generic_vote_sessions_publication_destination_check CHECK
            ((publication_channel_id IS NULL) = (publication_guild_id IS NULL))""")


def downgrade() -> None:
    op.execute("ALTER TABLE generic_vote_sessions DROP COLUMN publication_channel_id, DROP COLUMN publication_guild_id")
