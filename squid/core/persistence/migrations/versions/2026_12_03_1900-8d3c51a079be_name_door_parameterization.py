"""Name the parameterization on stored doors, drafts and recalculation proposals."""

from alembic import op

revision = "8d3c51a079be"
down_revision = "3ec8b79c691d"
branch_labels = None
depends_on = None


def _rename(old: str, new: str) -> None:
    op.alter_column("doors", old, new_column_name=new)
    op.alter_column("submission_drafts", f"door_{old}", new_column_name=f"door_{new}")
    op.execute(f"ALTER TABLE doors RENAME CONSTRAINT doors_{old}_version_check TO doors_{new}_version_check")
    op.execute(
        f"ALTER TABLE submission_drafts RENAME CONSTRAINT submission_drafts_{old}_check TO submission_drafts_{new}_check"
    )

    # The versioned history format keeps its JSON key. PostgreSQL stores the
    # SQL-language function body as text, so its column reference needs updating.
    op.execute(f"""
        DO $$ BEGIN
            EXECUTE replace(pg_get_functiondef('public.build_history_snapshot_v1(bigint)'::regprocedure),
                            'd.{old},', 'd.{new},');
        END $$;
    """)
    for column, prefix in (("facts", "door_"), ("before", ""), ("after", "")):
        op.execute(f"""
            UPDATE submission_revision_proposals
            SET "{column}" = ("{column}" - '{prefix}{old}')
                || jsonb_build_object('{prefix}{new}', "{column}" -> '{prefix}{old}')
            WHERE "{column}" ? '{prefix}{old}'
        """)


def upgrade() -> None:
    _rename("expansion", "parameterization")


def downgrade() -> None:
    _rename("parameterization", "expansion")
