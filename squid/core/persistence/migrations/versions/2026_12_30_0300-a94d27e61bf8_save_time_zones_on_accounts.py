"""Save time zones on accounts."""

import sqlalchemy as sa
from alembic import op

revision = "a94d27e61bf8"
down_revision = "5c0e9ab7d214"
branch_labels = None
depends_on = None
# The previous release reads poll_time_zones, so this is not compatible with it.


def upgrade() -> None:
    op.add_column(
        "accounts",
        sa.Column("time_zone", sa.Text, comment="IANA name of the zone the person's typed times are read in."),
    )
    # Scheduling a poll used to save the default, so UTC doesn't show that anyone chose it.
    op.execute(
        "UPDATE accounts SET time_zone = zone FROM poll_time_zones "
        "WHERE account_id = accounts.id AND zone <> 'UTC' AND zone NOT LIKE 'Etc/%'"
    )
    op.drop_table("poll_time_zones")


def downgrade() -> None:
    op.create_table(
        "poll_time_zones",
        sa.Column("account_id", sa.Integer, sa.ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("zone", sa.Text, nullable=False),
        comment="The author's preferred time zone for poll scheduling.",
    )
    op.execute("INSERT INTO poll_time_zones SELECT id, time_zone FROM accounts WHERE time_zone IS NOT NULL")
    op.drop_column("accounts", "time_zone")
