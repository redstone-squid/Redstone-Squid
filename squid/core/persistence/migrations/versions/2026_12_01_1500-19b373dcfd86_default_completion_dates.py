"""Fill missing completion dates from the submission date."""

from alembic import op

revision = "19b373dcfd86"
down_revision = "b2af693df871"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Commit any earlier audited backfill before opening this transaction's edit scope.
    with op.get_context().autocommit_block():
        pass
    op.execute("""
        SELECT public.begin_build_edit(jsonb_build_object(
            'operation', 'recalculation', 'source', 'default_completion_dates',
            'actor_system', 'migration', 'operation_id', gen_random_uuid()
        ))
    """)
    op.execute("""
        UPDATE public.builds
        SET completion_time = to_char(coalesce(completion_at, submission_time) AT TIME ZONE 'UTC', 'YYYY-MM-DD')
        WHERE completion_time IS NULL OR completion_time ~ '^[[:space:]]*$'
    """)
    op.execute("SELECT public.close_build_edit()")


def downgrade() -> None:
    """Keep historical completion dates on downgrade."""
