"""Share external image host cooldowns between worker claims."""

from alembic import op

revision = "32d92b81a430"
down_revision = "31c27e0218aa"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE image_mirror_host_cooldowns (
            host text PRIMARY KEY,
            retry_at timestamptz NOT NULL
        )
    """)


def downgrade() -> None:
    op.drop_table("image_mirror_host_cooldowns")
