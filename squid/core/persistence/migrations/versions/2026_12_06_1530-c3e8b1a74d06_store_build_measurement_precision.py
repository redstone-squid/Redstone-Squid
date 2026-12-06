"""Store reported volume and the precision of build measurements."""

import sqlalchemy as sa

from alembic import op

revision = "c3e8b1a74d06"
down_revision = "f1d3b7a92c48"
branch_labels = None
depends_on = None

_TIMINGS = {
    "normal_opening_time": "opening_time",
    "normal_closing_time": "closing_time",
    "visible_opening_time": "opening_visible_time",
    "visible_closing_time": "closing_visible_time",
    "opening_reset_time": "opening_reset_time",
    "closing_reset_time": "closing_reset_time",
}
_BUILD_FIELDS = ("reported_volume", "reported_volume_approximate", "dimensions_approximate")


def _update_snapshot(*, upgrade: bool) -> None:
    definition = op.get_bind().scalar(
        sa.text("SELECT pg_get_functiondef('public.build_history_snapshot_v1(bigint)'::regprocedure)")
    )
    replacements = {
        "'depth', b.depth": {name: f"b.{name}" for name in _BUILD_FIELDS},
        **{
            f"'closing_reset_time', {alias}.closing_reset_time": {
                f"{name}_approximate": f"{alias}.{column}_approximate" for name, column in _TIMINGS.items()
            }
            for alias in ("d", "e")
        },
    }
    for old, fields in replacements.items():
        new = old + "".join(f", '{name}', {expression}" for name, expression in fields.items())
        source, target = (old, new) if upgrade else (new, old)
        if definition.count(source) != 1:
            msg = "Unexpected definition of build_history_snapshot_v1"
            raise RuntimeError(msg)
        definition = definition.replace(source, target)
    op.execute(definition)


def upgrade() -> None:
    op.add_column("builds", sa.Column("reported_volume", sa.BigInteger()))
    for name in _BUILD_FIELDS[1:]:
        op.add_column("builds", sa.Column(name, sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_check_constraint("builds_reported_volume_positive", "builds", "reported_volume > 0")
    op.create_check_constraint(
        "builds_reported_volume_precision", "builds", "NOT reported_volume_approximate OR reported_volume IS NOT NULL"
    )
    op.create_check_constraint(
        "builds_dimensions_precision",
        "builds",
        "NOT dimensions_approximate OR coalesce(width, height, depth) IS NOT NULL",
    )
    for name in _TIMINGS.values():
        flag = f"{name}_approximate"
        op.add_column("entrances", sa.Column(flag, sa.Boolean(), nullable=False, server_default=sa.false()))
        op.create_check_constraint(f"entrances_{name}_precision", "entrances", f"NOT {flag} OR {name} IS NOT NULL")
    _update_snapshot(upgrade=True)


def downgrade() -> None:
    _update_snapshot(upgrade=False)
    for name in _TIMINGS.values():
        op.drop_column("entrances", f"{name}_approximate")
    for name in reversed(_BUILD_FIELDS):
        op.drop_column("builds", name)
