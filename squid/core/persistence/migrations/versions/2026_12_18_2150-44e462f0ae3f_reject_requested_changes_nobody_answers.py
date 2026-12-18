"""Reject requested changes nobody answers.

`changes_response_days` is how long requested changes may go unanswered before Squid rejects
the build with the `no_response` reason.

Revision ID: 44e462f0ae3f
Revises: d57fdec0fb5f
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "44e462f0ae3f"
down_revision: str | Sequence[str] | None = "d57fdec0fb5f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# A defaulted column, which the previous release ignores.
compatible_with_parent = True


def upgrade() -> None:
    """Apply this revision."""
    op.add_column(
        "runtime_settings",
        sa.Column("changes_response_days", sa.Integer(), server_default=sa.text("30"), nullable=False),
    )
    op.create_check_constraint(
        "runtime_settings_changes_response", "runtime_settings", "changes_response_days BETWEEN 1 AND 365"
    )


def downgrade() -> None:
    """Revert this revision when the operation is safe."""
    op.drop_column("runtime_settings", "changes_response_days")
