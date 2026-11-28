"""Describe a ledger entry's definition as its rules revision, since its wording changes in place."""

from alembic import op

revision: str = "8a3f6d1c0b52"
down_revision: str | None = "c41e7a9b2d05"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.alter_column(
        "title_ledger",
        "definition_id",
        comment="The rules revision the entry was published under; a retirement keeps the last one.",
    )


def downgrade() -> None:
    op.alter_column(
        "title_ledger",
        "definition_id",
        comment="The wording and rules the entry was published under; a retirement keeps the last one.",
    )
