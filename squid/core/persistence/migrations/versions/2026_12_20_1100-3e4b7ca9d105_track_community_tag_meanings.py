"""Preserve tag meanings and the source of reassigned labels."""

from alembic import op
from sqlalchemy import text

revision = "3e4b7ca9d105"
down_revision = "b2316f7a9cd4"
branch_labels = None
depends_on = None

_BEFORE = "'origin', r.origin"
_AFTER = _BEFORE + ", 'definition_revision', r.definition_revision, 'inherited_from', r.inherited_from"


def _snapshot(before: str, after: str) -> None:
    definition = op.get_bind().scalar(
        text("SELECT pg_get_functiondef('public.build_history_snapshot_v1(bigint)'::regprocedure)")
    )
    assert definition is not None and before in definition
    op.execute(definition.replace(before, after))


def upgrade() -> None:
    # Old assignments have no reliable evidence of which revision the editor saw.
    op.execute("ALTER TABLE build_tag_assignments ADD definition_revision bigint, ADD inherited_from bigint")
    op.execute("ALTER TABLE tag_definitions ADD previous_meanings jsonb NOT NULL DEFAULT '[]'")
    _snapshot(_BEFORE, _AFTER)


def downgrade() -> None:
    _snapshot(_AFTER, _BEFORE)
    op.execute("ALTER TABLE tag_definitions DROP previous_meanings")
    op.execute("ALTER TABLE build_tag_assignments DROP definition_revision, DROP inherited_from")
