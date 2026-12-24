"""Stop storing voters' guild roles, and record who the bot gave the case staff role."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY

from alembic import op

revision = "e52b8c07d1f4"
down_revision = "c4e81d6f3b27"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_table("voter_guild_members")
    op.create_table(
        "case_staff_role_holders",
        sa.Column("role_id", sa.BigInteger(), nullable=False),
        sa.Column("discord_user_id", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("role_id", "discord_user_id", name="case_staff_role_holders_pkey"),
        comment="A Discord user the bot gave the case staff role, so it knows whom to take it from.",
    )


def downgrade() -> None:
    op.drop_table("case_staff_role_holders")
    op.create_table(
        "voter_guild_members",
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("discord_user_id", sa.BigInteger(), nullable=False),
        sa.Column("role_ids", ARRAY(sa.BigInteger()), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("manage_server", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "synced_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
            comment="When the bot last saw this membership; a complete guild sync forgets older rows.",
        ),
        sa.ForeignKeyConstraint(
            ["account_id"], ["accounts.id"], name="voter_guild_members_account_id_fkey", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("guild_id", "account_id", name="voter_guild_members_pkey"),
        comment="A consented voter's roles in one guild, as the bot last saw them.",
    )
    op.create_index("voter_guild_members_discord_user_idx", "voter_guild_members", ["guild_id", "discord_user_id"])
