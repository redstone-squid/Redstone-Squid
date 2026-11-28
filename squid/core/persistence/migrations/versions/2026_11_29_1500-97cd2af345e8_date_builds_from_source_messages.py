"""Date builds from the Discord message that submitted them."""

from alembic import op

revision = "97cd2af345e8"
down_revision = "a7b39d182ce4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        SELECT public.begin_build_edit(jsonb_build_object(
            'operation', 'recalculation', 'source', 'date_builds_from_source_messages',
            'actor_system', 'migration', 'operation_id', gen_random_uuid()
        ))
    """)
    op.execute("""
        WITH first_source AS (
            SELECT DISTINCT ON (build_id) build_id,
                timestamptz '2015-01-01 00:00:00+00'
                    + (message_id >> 22) * interval '1 millisecond' AS submitted
            FROM public.build_source_messages
            ORDER BY build_id, position, message_id
        )
        UPDATE public.builds AS b SET submission_time = s.submitted
        FROM first_source AS s
        WHERE b.id = s.build_id AND b.submission_time IS DISTINCT FROM s.submitted
    """)
    op.execute("SELECT public.close_build_edit()")


def downgrade() -> None:
    """Keep corrected historical dates on downgrade."""
