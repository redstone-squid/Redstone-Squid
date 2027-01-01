"""Record edits in conversations, and keep requested changes open until the author answers them."""

from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision = "5b8e2c94d7f1"
down_revision = "d38e6af1b052"
branch_labels = None
depends_on = None
compatible_with_parent = True

_SQL = Path(__file__).parents[1] / "sql"


def upgrade() -> None:
    op.add_column(
        "conversation_entries", sa.Column("field", sa.Text(), comment="The edit-form field a message or note is about.")
    )
    op.create_check_constraint(
        "conversation_entries_field_check", "conversation_entries", "field IS NULL OR kind <> 'event'"
    )
    _allow_events("'approved', 'rejected', 'changes_requested', 'resubmitted', 'reopened', 'edited'")
    _replace_function("timeline_after_record_submission_decision.sql")


def downgrade() -> None:
    op.execute("DELETE FROM conversation_entries WHERE event = 'edited'")
    _replace_function("version_spec_after_record_submission_decision.sql")
    _allow_events("'approved', 'rejected', 'changes_requested', 'resubmitted', 'reopened'")
    op.drop_constraint("conversation_entries_field_check", "conversation_entries")
    op.drop_column("conversation_entries", "field")


def _allow_events(events: str) -> None:
    op.drop_constraint("conversation_entries_event_kind_check", "conversation_entries")
    op.create_check_constraint("conversation_entries_event_kind_check", "conversation_entries", f"event IN ({events})")


def _replace_function(name: str) -> None:
    op.execute((_SQL / name).read_text().replace(":", "\\:"))
