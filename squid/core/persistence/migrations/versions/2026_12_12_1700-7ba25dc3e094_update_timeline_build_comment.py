"""Use results in the timeline build table comment."""

from alembic import op

revision = "7ba25dc3e094"
down_revision = "57cde4b9a2c6"
branch_labels = None
depends_on = None
compatible_with_parent = True

_TABLE = "record_timeline_outcome_builds"
_OLD = "A build that holds or ties an outcome, so a build's standings can be found."
_NEW = "A build that holds or ties an outcome, so a build's results can be found."


def upgrade() -> None:
    op.create_table_comment(_TABLE, _NEW, existing_comment=_OLD)


def downgrade() -> None:
    op.create_table_comment(_TABLE, _OLD, existing_comment=_NEW)
