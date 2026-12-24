"""Repair stored creator notifications, whose build snapshot was nested one level too deep."""

from alembic import op

revision = "7d3c1f9ab264"
down_revision = "e52b8c07d1f4"
branch_labels = None
depends_on = None
compatible_with_parent = True


def upgrade() -> None:
    op.execute(
        """
        UPDATE notifications
        SET payload = payload || (payload->'build_snapshot')
        WHERE kind = 'creator_build_confirmed' AND payload->'build_snapshot' ? 'build_snapshot'
        """
    )


def downgrade() -> None:
    """The nested form could not be read, so there is nothing to restore."""
