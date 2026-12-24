"""Count a completion year or month from its end, so more specific dates come first."""

from alembic import op

revision = "c58a0e7d31b4"
down_revision = "d4e107de53ca"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A transaction allows one build edit scope, and an earlier migration may have used this one's.
    with op.get_context().autocommit_block():
        pass
    op.execute("""
        SELECT public.begin_build_edit(jsonb_build_object(
            'operation', 'recalculation', 'source', 'date_partial_completions_at_their_end',
            'actor_system', 'migration', 'operation_id', gen_random_uuid()
        ))
    """)
    # Only dates still at the start the old rule gave them. The update trigger queues their records.
    op.execute("""
        WITH partial AS (
            SELECT id, make_timestamptz(
                left(note, 4)::int, coalesce(nullif(substr(note, 6, 2), '')::int, 1), 1, 0, 0, 0, 'UTC'
            ) AS started, CASE WHEN length(note) = 4 THEN interval '1 year' ELSE interval '1 month' END AS length
            FROM (
                SELECT id, btrim(completion_time) AS note
                FROM public.builds
                WHERE btrim(completion_time) ~ '^[0-9]{4}(-(0[1-9]|1[0-2]))?$'
                    AND left(btrim(completion_time), 4) <> '0000'
                OFFSET 0
            ) AS noted
        )
        UPDATE public.builds AS build
        SET completion_at = (partial.started AT TIME ZONE 'UTC' + partial.length - interval '1 second') AT TIME ZONE 'UTC'
        FROM partial
        WHERE build.id = partial.id AND build.completion_at = partial.started
    """)
    op.execute("SELECT public.close_build_edit()")


def downgrade() -> None:
    """Keep the later dates on downgrade."""
