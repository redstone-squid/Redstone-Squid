"""Allow notifications that invite an account to edit a draft."""

from alembic import op

revision = "e3b7c9d2a4f6"
down_revision = "c5e8a1d3f7b2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("notifications_kind_check", "notifications", type_="check")
    op.create_check_constraint(
        "notifications_kind_check",
        "notifications",
        "kind IN ('build_confirmed', 'build_denied', 'creator_build_confirmed', 'draft_shared', "
        "'record_gained', 'record_retired', 'staff_build_submitted')",
    )


def downgrade() -> None:
    op.execute("DELETE FROM public.notifications WHERE kind = 'draft_shared'")
    op.drop_constraint("notifications_kind_check", "notifications", type_="check")
    op.create_check_constraint(
        "notifications_kind_check",
        "notifications",
        "kind IN ('build_confirmed', 'build_denied', 'creator_build_confirmed', "
        "'record_gained', 'record_retired', 'staff_build_submitted')",
    )
