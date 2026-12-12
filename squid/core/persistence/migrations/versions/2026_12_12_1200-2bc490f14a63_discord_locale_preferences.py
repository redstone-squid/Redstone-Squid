"""Allow Discord readers to choose a language before linking an account."""

import sqlalchemy as sa
from alembic import op

revision = "2bc490f14a63"
down_revision = "51df2b8a90ce"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "discord_locale_preferences",
        sa.Column("discord_id", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("locale", sa.Text(), nullable=False),
        comment="Language for private bot replies to a Discord user.",
    )


def downgrade() -> None:
    op.drop_table("discord_locale_preferences")
