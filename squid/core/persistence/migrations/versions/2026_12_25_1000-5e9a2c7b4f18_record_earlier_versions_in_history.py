"""Record a build's earlier version and iteration note in its history."""

import sqlalchemy as sa
from alembic import op

revision = "5e9a2c7b4f18"
down_revision = "7d3c1f9ab264"
branch_labels = None
depends_on = None
compatible_with_parent = True

_OLD = "'sponsor_website_url', b.sponsor_website_url"
_NEW = f"{_OLD}, 'predecessor_id', b.predecessor_id, 'iteration_note', b.iteration_note"


def _snapshot(before: str, after: str) -> None:
    definition = op.get_bind().scalar(
        sa.text("SELECT pg_get_functiondef('public.build_history_snapshot_v1(bigint)'::regprocedure)")
    )
    if not definition or before not in definition:
        msg = "Unexpected build history projection"
        raise RuntimeError(msg)
    op.get_bind().exec_driver_sql(definition.replace(before, after))


def upgrade() -> None:
    _snapshot(_OLD, _NEW)


def downgrade() -> None:
    _snapshot(_NEW, _OLD)
