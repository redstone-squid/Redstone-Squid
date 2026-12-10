"""Store one optional display role on a build credit."""

import sqlalchemy as sa
from alembic import op

revision = "6ba99854d57a"
down_revision = "3f8a6d2e9b14"
branch_labels = None
depends_on = None

_BEFORE = "'role', c.role, 'attribution', c.attribution"
_AFTER = "'role', c.role, 'display_role', c.display_role, 'attribution', c.attribution"


def _update_snapshot(before: str, after: str) -> None:
    definition = op.get_bind().scalar(
        sa.text("SELECT pg_get_functiondef('public.build_history_snapshot_v1(bigint)'::regprocedure)")
    )
    assert definition is not None and before in definition
    op.execute(definition.replace(before, after))


def upgrade() -> None:
    op.add_column("build_credits", sa.Column("display_role", sa.Text(), nullable=True))
    _update_snapshot(_BEFORE, _AFTER)


def downgrade() -> None:
    _update_snapshot(_AFTER, _BEFORE)
    op.drop_column("build_credits", "display_role")
