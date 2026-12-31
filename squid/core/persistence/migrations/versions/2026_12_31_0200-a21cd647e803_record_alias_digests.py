"""Remember pending release transitions until the catalogue catches up."""

from alembic import op

revision = "a21cd647e803"
down_revision = "f1532f4a1ac9"
branch_labels = None
depends_on = None
compatible_with_parent = False

_KINDS = """'build_confirmed', 'build_denied', 'creator_build_confirmed', 'draft_shared',
'record_gained', 'record_retired', 'staff_build_submitted', 'search_match',
'case_update', 'staff_case_reply', 'claim_resolved'"""


def upgrade() -> None:
    op.execute(
        "ALTER TABLE record_version_aliases ADD COLUMN previous_version_id smallint, ADD COLUMN ready_at timestamptz"
    )
    op.drop_constraint("notifications_kind_check", "notifications")
    op.create_check_constraint(
        "notifications_kind_check", "notifications", f"kind IN ({_KINDS}, 'record_alias_changed')"
    )


def downgrade() -> None:
    op.execute("DELETE FROM notifications WHERE kind = 'record_alias_changed'")
    op.drop_constraint("notifications_kind_check", "notifications")
    op.create_check_constraint("notifications_kind_check", "notifications", f"kind IN ({_KINDS})")
    op.execute("ALTER TABLE record_version_aliases DROP COLUMN previous_version_id, DROP COLUMN ready_at")
