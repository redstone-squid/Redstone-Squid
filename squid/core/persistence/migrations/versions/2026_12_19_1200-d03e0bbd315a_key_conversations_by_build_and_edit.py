"""Key conversations by build and proposed edit.

A conversation was keyed by a text subject, `build` with a build ID or `build_edit` with a
submission ID, with no foreign key. It now points at its build, and at the proposed edit when it
is about one. Conversations whose build is gone are dropped.

`decision` copied the submission's status and could disagree with it, so it goes too. Downgrading
restores it from each conversation's latest decision event.

Revision ID: d03e0bbd315a
Revises: 3c60c48a5ee1
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d03e0bbd315a"
down_revision: str | Sequence[str] | None = "3c60c48a5ee1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# The previous release reads the subject columns, so it cannot run on this schema.
compatible_with_parent = False

_ENTRIES_COMMENT = (
    "A message, staff note or review event.\n\nMessages and events never change. A note typed in the case forum"
    " follows its Discord message\nwhen that is edited or deleted."
)
_OLD_ENTRIES_COMMENT = "A message, staff note or review event, never changed once written."


def upgrade() -> None:
    """Apply this revision."""
    op.add_column("conversations", sa.Column("build_id", sa.BigInteger(), nullable=True))
    op.add_column(
        "conversations",
        sa.Column(
            "edit_submission_id",
            sa.Uuid(),
            nullable=True,
            comment="The proposed edit; None for the build's own review.",
        ),
    )
    op.execute("UPDATE conversations SET build_id = subject_key::bigint WHERE subject_kind = 'build'")
    op.execute(
        "UPDATE conversations c SET build_id = s.build_id, edit_submission_id = s.id FROM build_submissions s "
        "WHERE c.subject_kind = 'build_edit' AND s.id = c.subject_key::uuid"
    )
    op.execute(
        "DELETE FROM conversations c WHERE c.build_id IS NULL "
        "OR NOT EXISTS (SELECT 1 FROM builds b WHERE b.id = c.build_id)"
    )
    op.alter_column("conversations", "build_id", nullable=False)
    op.drop_constraint("conversations_subject_key", "conversations", type_="unique")
    op.drop_constraint("conversations_subject_kind_check", "conversations", type_="check")
    op.drop_constraint("conversations_decision_check", "conversations", type_="check")
    op.drop_column("conversations", "subject_kind")
    op.drop_column("conversations", "subject_key")
    op.drop_column("conversations", "decision")
    op.create_foreign_key(
        "conversations_build_id_fkey", "conversations", "builds", ["build_id"], ["id"], ondelete="CASCADE"
    )
    op.create_foreign_key(
        "conversations_edit_submission_id_fkey",
        "conversations",
        "build_submissions",
        ["edit_submission_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_unique_constraint("conversations_edit_submission_id_key", "conversations", ["edit_submission_id"])
    op.create_index(
        "conversations_build_key",
        "conversations",
        ["build_id"],
        unique=True,
        postgresql_where=sa.text("edit_submission_id IS NULL"),
    )
    op.create_table_comment(
        "conversations",
        "A build's own review, or one proposed edit to it, with who it waits on.",
        existing_comment="One review subject's timeline, with who it waits on.",
    )
    # Notes typed in the forum became editable in e91a2c0d8, which left this comment behind.
    op.create_table_comment("conversation_entries", _ENTRIES_COMMENT, existing_comment=_OLD_ENTRIES_COMMENT)


def downgrade() -> None:
    """Revert this revision when the operation is safe."""
    op.add_column("conversations", sa.Column("subject_kind", sa.Text(), nullable=True))
    op.add_column("conversations", sa.Column("subject_key", sa.Text(), nullable=True))
    op.add_column(
        "conversations",
        sa.Column(
            "decision",
            sa.Text(),
            nullable=True,
            comment="The staff decision in force; None while staff have not decided.",
        ),
    )
    op.execute(
        "UPDATE conversations SET subject_kind = CASE WHEN edit_submission_id IS NULL THEN 'build' ELSE 'build_edit' END, "
        "subject_key = coalesce(edit_submission_id::text, build_id::text)"
    )
    op.execute(
        "UPDATE conversations c SET decision = latest.event FROM ("
        "SELECT DISTINCT ON (conversation_id) conversation_id, event FROM conversation_entries "
        "WHERE kind = 'event' ORDER BY conversation_id, id DESC) latest "
        "WHERE latest.conversation_id = c.id AND latest.event IN ('approved', 'rejected', 'changes_requested')"
    )
    op.alter_column("conversations", "subject_kind", nullable=False)
    op.alter_column("conversations", "subject_key", nullable=False)
    op.drop_index(
        "conversations_build_key", table_name="conversations", postgresql_where=sa.text("edit_submission_id IS NULL")
    )
    op.drop_constraint("conversations_edit_submission_id_key", "conversations", type_="unique")
    op.drop_constraint("conversations_edit_submission_id_fkey", "conversations", type_="foreignkey")
    op.drop_constraint("conversations_build_id_fkey", "conversations", type_="foreignkey")
    op.drop_column("conversations", "edit_submission_id")
    op.drop_column("conversations", "build_id")
    op.create_check_constraint(
        "conversations_decision_check", "conversations", "decision IN ('approved', 'rejected', 'changes_requested')"
    )
    op.create_check_constraint(
        "conversations_subject_kind_check", "conversations", "subject_kind IN ('build', 'build_edit')"
    )
    op.create_unique_constraint("conversations_subject_key", "conversations", ["subject_kind", "subject_key"])
    op.create_table_comment(
        "conversations",
        "One review subject's timeline, with who it waits on.",
        existing_comment="A build's own review, or one proposed edit to it, with who it waits on.",
    )
    op.create_table_comment("conversation_entries", _OLD_ENTRIES_COMMENT, existing_comment=_ENTRIES_COMMENT)
