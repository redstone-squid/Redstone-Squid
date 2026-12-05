"""Store submission-time completion defaults as timestamps."""

from alembic import op

revision = "8d0f4a6c2b71"
down_revision = "c3e8f1a2b4d6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        pass
    op.execute("""
        SELECT public.begin_build_edit(jsonb_build_object(
            'operation', 'recalculation', 'source', 'move_default_completion_dates',
            'actor_system', 'migration', 'operation_id', gen_random_uuid()
        ))
    """)
    # Use audit history to distinguish the generated date from identical submitter text.
    op.execute("""
        UPDATE public.builds AS build
        SET completion_time = prior.snapshot #>> '{build,completion_time}',
            completion_at = coalesce(build.completion_at, build.submission_time)
        FROM public.build_edit_history AS backfill
        JOIN public.build_history_states AS prior ON prior.id = backfill.before_state_id
        JOIN public.build_history_states AS filled ON filled.id = backfill.after_state_id
        WHERE backfill.source = 'default_completion_dates'
          AND backfill.actor_system = 'migration'
          AND build.id = backfill.build_id
          AND build.completion_time = (filled.snapshot #>> '{build,completion_time}')
          AND NOT EXISTS (
              SELECT 1
              FROM public.build_edit_history AS later
              JOIN public.build_history_states AS before_edit ON before_edit.id = later.before_state_id
              JOIN public.build_history_states AS after_edit ON after_edit.id = later.after_state_id
              WHERE later.build_id = build.id AND after_edit.id > filled.id
                AND (before_edit.snapshot #>> '{build,completion_time}')
                    IS DISTINCT FROM (after_edit.snapshot #>> '{build,completion_time}')
          )
    """)
    op.execute("""
        UPDATE public.builds
        SET completion_at = submission_time
        WHERE completion_at IS NULL
          AND submission_time IS NOT NULL
          AND (completion_time IS NULL OR completion_time ~ '^[[:space:]]*$')
    """)
    op.execute("SELECT public.close_build_edit()")


def downgrade() -> None:
    """Keep repaired completion timestamps on downgrade."""
