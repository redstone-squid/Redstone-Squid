"""Notify members when a credit claim is decided."""

from alembic import op

revision = "b67c32a82194"
down_revision = "e7a41c9d5b20"
branch_labels = None
depends_on = None

_KINDS = (
    "'build_confirmed', 'build_denied', 'creator_build_confirmed', 'draft_shared', "
    "'record_gained', 'record_retired', 'staff_build_submitted', 'search_match', "
    "'case_update', 'staff_case_reply'"
)


def upgrade() -> None:
    op.drop_constraint("notifications_kind_check", "notifications", type_="check")
    op.create_check_constraint("notifications_kind_check", "notifications", f"kind IN ({_KINDS}, 'claim_resolved')")


def downgrade() -> None:
    op.execute("DELETE FROM notifications WHERE kind = 'claim_resolved'")
    op.drop_constraint("notifications_kind_check", "notifications", type_="check")
    op.create_check_constraint("notifications_kind_check", "notifications", f"kind IN ({_KINDS})")
