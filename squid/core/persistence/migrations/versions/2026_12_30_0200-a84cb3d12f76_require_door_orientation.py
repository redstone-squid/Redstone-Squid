"""Default missing door orientations to Door."""

from alembic import op

revision = "a84cb3d12f76"
down_revision = "17d816c4a982"
branch_labels = None
depends_on = None
compatible_with_parent = False


def upgrade() -> None:
    op.execute("""
        SELECT public.begin_build_edit(jsonb_build_object(
            'operation', 'recalculation', 'source', 'default_door_orientation',
            'actor_system', 'migration', 'operation_id', gen_random_uuid()
        ))
    """)
    op.execute("UPDATE public.doors SET orientation = 'Door' WHERE orientation IS NULL")
    op.execute("SELECT public.close_build_edit()")
    # Flush pending history triggers before altering the table.
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.alter_column("doors", "orientation", nullable=False, server_default="Door")
    op.execute("SET CONSTRAINTS ALL DEFERRED")


def downgrade() -> None:
    op.alter_column("doors", "orientation", nullable=True, server_default=None)
