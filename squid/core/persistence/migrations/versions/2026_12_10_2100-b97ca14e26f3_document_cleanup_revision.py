"""Document the build revision recorded by description cleanup."""

from alembic import op

revision = "b97ca14e26f3"
down_revision = "f6a433d06bbb"
branch_labels = None
depends_on = None

_COMMENT = "The build revision inspected by the description cleanup, if it filed this report."


def upgrade() -> None:
    op.alter_column("catalogue_reports", "cleanup_revision", comment=_COMMENT)


def downgrade() -> None:
    op.alter_column("catalogue_reports", "cleanup_revision", comment=None, existing_comment=_COMMENT)
