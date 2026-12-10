"""Re-render every primary schematic in the website's 8:5 preview frame."""

from alembic import op

revision = "3f8a6d2e9b14"
down_revision = "9c4e2b7d1a65"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The new render recipe misses the render cache, so each build renders and publishes again.
    op.execute("""
        INSERT INTO schematic_render_queue (build_id)
        SELECT build_id FROM build_schematics WHERE is_primary
        ON CONFLICT (build_id) DO NOTHING
    """)


def downgrade() -> None:
    pass
