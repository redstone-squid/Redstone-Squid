"""Notify both sides of a case conversation.

Staff messages and decisions reach the submitter as `case_update`; the submitter's messages
reach staff as `staff_case_reply`.

Revision ID: 843ed06bff82
Revises: 09a0247764f7
"""

from alembic import op

revision = "843ed06bff82"
down_revision = "09a0247764f7"
branch_labels = None
depends_on = None

# The previous release cannot parse the new kinds in an inbox.
compatible_with_parent = False

_KINDS = (
    "'build_confirmed', 'build_denied', 'creator_build_confirmed', 'draft_shared', "
    "'record_gained', 'record_retired', 'staff_build_submitted', 'search_match'"
)


def _kind_check(kinds: str) -> None:
    op.execute(f"""
        ALTER TABLE notifications DROP CONSTRAINT notifications_kind_check,
          ADD CONSTRAINT notifications_kind_check CHECK (kind IN ({kinds}))
    """)


def upgrade() -> None:
    _kind_check(f"{_KINDS}, 'case_update', 'staff_case_reply'")


def downgrade() -> None:
    op.execute("DELETE FROM notifications WHERE kind IN ('case_update', 'staff_case_reply')")
    _kind_check(_KINDS)
