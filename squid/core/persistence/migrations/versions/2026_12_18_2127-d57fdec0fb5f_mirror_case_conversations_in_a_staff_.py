"""Mirror case conversations in a staff forum.

Each conversation gets a post in the owner guild's case forum, and each entry a message in
it. Runtime settings name the forum and the staff role, both empty until configured.

Revision ID: d57fdec0fb5f
Revises: 843ed06bff82
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "d57fdec0fb5f"
down_revision: str | Sequence[str] | None = "843ed06bff82"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# Set to True only if the previous release can still read and write this schema.
# Only new tables and defaulted columns, which the previous release ignores.
compatible_with_parent = True


def upgrade() -> None:
    """Apply this revision."""
    op.create_table(
        "conversation_threads",
        sa.Column("conversation_id", sa.BigInteger(), nullable=False),
        sa.Column("thread_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["conversations.id"],
            name="conversation_threads_conversation_id_fkey",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("conversation_id", name=op.f("conversation_threads_pkey")),
        sa.UniqueConstraint("thread_id", name=op.f("conversation_threads_thread_id_key")),
        comment="The case forum post that mirrors a conversation on Discord.",
    )
    op.create_table(
        "conversation_deliveries",
        sa.Column("entry_id", sa.BigInteger(), nullable=False),
        sa.Column("thread_id", sa.BigInteger(), nullable=False),
        sa.Column("message_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["entry_id"], ["conversation_entries.id"], name="conversation_deliveries_entry_id_fkey", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("entry_id", name=op.f("conversation_deliveries_pkey")),
        sa.UniqueConstraint("message_id", name=op.f("conversation_deliveries_message_id_key")),
        comment="An entry's message in its case forum post.\n\nThe row is written before the bot sends, so a restart resends with the same nonce rather\nthan posting twice. `message_id` stays null until Discord accepts the message. A note typed\nin the forum is recorded as already delivered.",
    )
    op.add_column(
        "runtime_settings",
        sa.Column(
            "case_forum_channel_ids",
            postgresql.ARRAY(sa.BigInteger(), as_tuple=True),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
    )
    op.add_column(
        "runtime_settings",
        sa.Column(
            "case_staff_role_ids",
            postgresql.ARRAY(sa.BigInteger(), as_tuple=True),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    """Revert this revision when the operation is safe."""
    op.drop_column("runtime_settings", "case_staff_role_ids")
    op.drop_column("runtime_settings", "case_forum_channel_ids")
    op.drop_table("conversation_deliveries")
    op.drop_table("conversation_threads")
