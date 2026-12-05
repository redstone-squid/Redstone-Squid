"""Clear old import markers on builds with a retained manual submission."""

from alembic import op

revision = "5ef14c8d2a79"
down_revision = "8d0f4a6c2b71"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        pass
    op.execute("""
        SELECT public.begin_build_edit(jsonb_build_object(
            'operation', 'recalculation', 'source', 'clear_manual_build_import_markers',
            'actor_system', 'migration', 'operation_id', gen_random_uuid()
        ))
    """)
    op.execute("""
        UPDATE public.builds AS build
        SET ai_generated = false
        FROM public.submission_drafts AS draft
        WHERE build.source_submission_draft_id = draft.id
          AND build.ai_generated
          AND NOT draft.inferred
          AND draft.inference_run_id IS NULL
    """)
    op.execute("SELECT public.close_build_edit()")


def downgrade() -> None:
    """Keep corrected import markers on downgrade."""
