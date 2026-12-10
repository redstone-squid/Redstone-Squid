"""Preserve the convention used for a build's reported timings."""

import sqlalchemy as sa
from alembic import op

revision = "a19fe936a24b"
down_revision = "434d199607c8"
branch_labels = None
depends_on = None

_BEFORE = "'version_spec', b.version_spec"
_AFTER = _BEFORE + ", 'timing_convention', b.timing_convention"


def _update_snapshot(before: str, after: str) -> None:
    definition = op.get_bind().scalar(
        sa.text("SELECT pg_get_functiondef('public.build_history_snapshot_v1(bigint)'::regprocedure)")
    )
    assert definition is not None and before in definition
    op.execute(definition.replace(before, after))


def upgrade() -> None:
    op.add_column("builds", sa.Column("timing_convention", sa.Text(), nullable=True))
    op.create_check_constraint(
        "builds_timing_convention_check", "builds", "timing_convention IN ('oldest', 'mid', 'newest')"
    )
    _update_snapshot(_BEFORE, _AFTER)


def downgrade() -> None:
    _update_snapshot(_AFTER, _BEFORE)
    op.drop_constraint("builds_timing_convention_check", "builds", type_="check")
    op.drop_column("builds", "timing_convention")
