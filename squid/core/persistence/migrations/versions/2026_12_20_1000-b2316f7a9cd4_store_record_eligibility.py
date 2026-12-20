"""Preserve existing record exclusions independently of descriptive tags."""

from alembic import op
from sqlalchemy import text

revision = "b2316f7a9cd4"
down_revision = "5b1d7e3a9c42"
branch_labels = None
depends_on = None

_BEFORE = "'ai_generated', b.ai_generated"
_AFTER = _BEFORE + ", 'record_eligible', b.record_eligible"


def _snapshot(before: str, after: str) -> None:
    definition = op.get_bind().scalar(
        text("SELECT pg_get_functiondef('public.build_history_snapshot_v1(bigint)'::regprocedure)")
    )
    assert definition is not None and before in definition
    op.execute(definition.replace(before, after))


def upgrade() -> None:
    op.execute("ALTER TABLE builds ADD COLUMN record_eligible boolean NOT NULL DEFAULT true")
    op.execute("ALTER TABLE builds DISABLE TRIGGER builds_capture_edit")
    op.execute("""
        UPDATE builds SET record_eligible = false WHERE id IN (
            SELECT a.build_id FROM build_tag_assignments a
            JOIN tag_definitions t ON t.id = a.tag_id WHERE t.stable_key = 'shitpost'
        )
    """)
    op.execute("ALTER TABLE builds ENABLE TRIGGER builds_capture_edit")
    _snapshot(_BEFORE, _AFTER)


def downgrade() -> None:
    _snapshot(_AFTER, _BEFORE)
    op.execute("ALTER TABLE builds DROP COLUMN record_eligible")
