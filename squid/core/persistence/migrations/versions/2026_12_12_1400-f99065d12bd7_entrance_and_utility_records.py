"""Invalidate entrance and utility standings when their builds change."""

import sqlalchemy as sa
from alembic import op

revision = "f99065d12bd7"
down_revision = "8fa7d1bb2603"
branch_labels = None
depends_on = None

_BEFORE = "('door', 'extender')"
_AFTER = "('door', 'extender', 'entrance', 'utility')"


def _change_kinds(before: str, after: str) -> None:
    op.drop_constraint("record_input_generations_kind_check", "record_input_generations")
    op.create_check_constraint(
        "record_input_generations_kind_check", "record_input_generations", f"build_kind IN {after}"
    )
    definition = op.get_bind().scalar(
        sa.text("SELECT pg_get_functiondef('public.enqueue_build_change()'::regprocedure)")
    )
    assert definition is not None and definition.count(before) == 3
    op.execute(definition.replace(before, after))


def upgrade() -> None:
    _change_kinds(_BEFORE, _AFTER)
    op.execute("INSERT INTO record_input_generations (build_kind) VALUES ('entrance'), ('utility')")
    op.execute("""
        INSERT INTO record_recompute_queue (scope_key, build_kind, reasons)
        SELECT DISTINCT lower(category), lower(category), '["source_change"]'::jsonb
        FROM builds WHERE category IN ('Entrance', 'Utility')
        ON CONFLICT (scope_key) DO NOTHING
    """)


def downgrade() -> None:
    op.execute("DELETE FROM record_recompute_queue WHERE build_kind IN ('entrance', 'utility')")
    op.execute("DELETE FROM record_input_generations WHERE build_kind IN ('entrance', 'utility')")
    _change_kinds(_AFTER, _BEFORE)
