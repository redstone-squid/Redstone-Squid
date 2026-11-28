"""Requeue unsuccessful Imgur and Discord mirrors for source resolution."""

from alembic import op

revision = "31c27e0218aa"
down_revision = "18bba6204e5f"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Recreate claims with fresh IDs so an in-flight legacy fetch cannot overwrite the result.
    op.execute("""
        DELETE FROM build_image_mirrors
        WHERE content IS NULL AND lower(split_part(url, '/', 3)) IN
          ('imgur.com', 'www.imgur.com', 'cdn.discordapp.com', 'media.discordapp.net')
    """)


def downgrade() -> None:
    pass
