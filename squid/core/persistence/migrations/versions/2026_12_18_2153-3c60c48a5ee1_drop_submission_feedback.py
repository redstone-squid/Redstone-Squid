"""Drop submission feedback.

Rejection feedback moved to conversation events in 09a0247764f7, and nothing reads or writes
`build_submissions.feedback` since. Downgrading restores an empty column.

Revision ID: 3c60c48a5ee1
Revises: 44e462f0ae3f
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "3c60c48a5ee1"
down_revision: str | Sequence[str] | None = "44e462f0ae3f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# The previous release still maps the column, so it cannot run on this schema.
compatible_with_parent = False


def upgrade() -> None:
    """Apply this revision."""
    op.drop_column("build_submissions", "feedback")


def downgrade() -> None:
    """Revert this revision when the operation is safe."""
    op.add_column("build_submissions", sa.Column("feedback", sa.Text(), nullable=True))
