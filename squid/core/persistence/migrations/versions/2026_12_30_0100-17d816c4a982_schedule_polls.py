"""Schedule polls."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "17d816c4a982"
down_revision = "f27b9d3ac614"
branch_labels = None
depends_on = None
compatible_with_parent = True


def upgrade() -> None:
    op.create_table(
        "poll_time_zones",
        sa.Column("account_id", sa.Integer, sa.ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("zone", sa.Text, nullable=False),
        comment="The author's preferred time zone for poll scheduling.",
    )
    op.create_table(
        "poll_schedules",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("account_id", sa.Integer, sa.ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("discord_id", sa.BigInteger, nullable=False),
        sa.Column("guild_id", sa.BigInteger, nullable=False, index=True),
        sa.Column("channel_id", sa.BigInteger, nullable=False),
        sa.Column("starts", sa.DateTime(timezone=True), nullable=False),
        sa.Column("next_attempt", sa.DateTime(timezone=True), index=True),
        sa.Column("failures", sa.Integer, nullable=False),
        sa.Column("settings", JSONB, nullable=False),
        comment="Private poll drafts awaiting publication.",
    )


def downgrade() -> None:
    op.drop_table("poll_schedules")
    op.drop_table("poll_time_zones")
