"""Let a merge ticket be offered to one account instead of carrying a code.

Linking an identity that another account holds proves control of that account, so the
link offers its owner's account to the linking one. Such a ticket names the only account
that may redeem it and has no code.
"""

import sqlalchemy as sa
from alembic import op

revision: str = "d4e8a1f6c372"
down_revision: str | None = "b5d17e2c9a43"
branch_labels: str | None = None
depends_on: str | None = None


_CODE_COMMENT = "Digest of the code shown once when the ticket is minted."


def upgrade() -> None:
    op.add_column(
        "account_merge_tickets",
        sa.Column(
            "offered_to_account_id",
            sa.Integer(),
            nullable=True,
            comment="The only account that may redeem this ticket, or None for a code anyone may redeem.",
        ),
    )
    op.alter_column("account_merge_tickets", "code_digest", comment=f"{_CODE_COMMENT[:-1]}; empty for an offer.")
    op.create_foreign_key(
        "account_merge_tickets_offered_to_account_id_fkey",
        "account_merge_tickets",
        "accounts",
        ["offered_to_account_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_check_constraint(
        "account_merge_tickets_code_or_offer",
        "account_merge_tickets",
        "(offered_to_account_id IS NULL) = (code_digest <> '') AND offered_to_account_id IS DISTINCT FROM account_id",
    )


def downgrade() -> None:
    op.execute("DELETE FROM account_merge_tickets WHERE offered_to_account_id IS NOT NULL")
    op.drop_constraint("account_merge_tickets_code_or_offer", "account_merge_tickets", type_="check")
    op.drop_constraint("account_merge_tickets_offered_to_account_id_fkey", "account_merge_tickets", type_="foreignkey")
    op.drop_column("account_merge_tickets", "offered_to_account_id")
    op.alter_column("account_merge_tickets", "code_digest", comment=_CODE_COMMENT)
