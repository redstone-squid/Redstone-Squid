"""Name entrance timings consistently and store reset durations."""

import sqlalchemy as sa

from alembic import op

revision = "7b6dc92e4fa1"
down_revision = "0a6d9fc182be"
branch_labels = None
depends_on = None

_RENAMES = {
    "normal_opening_time": "opening_time",
    "normal_closing_time": "closing_time",
    "visible_opening_time": "opening_visible_time",
    "visible_closing_time": "closing_visible_time",
}
_RESET_COLUMNS = ("opening_reset_time", "closing_reset_time")
_OLD_ENTRANCE = "to_jsonb(e) - 'build_id'"
_NEW_ENTRANCE = (
    "jsonb_build_object('door_width', e.door_width, 'door_height', e.door_height, 'door_depth', e.door_depth, "
    + ", ".join(f"'{old}', e.{new}" for old, new in _RENAMES.items())
    + ", 'opening_reset_time', e.opening_reset_time, 'closing_reset_time', e.closing_reset_time)"
)
_OLD_DOOR = ", ".join(f"'{old}', d.{old}" for old in _RENAMES)
_NEW_DOOR = (
    ", ".join(f"'{old}', d.{new}" for old, new in _RENAMES.items())
    + ", 'opening_reset_time', d.opening_reset_time, 'closing_reset_time', d.closing_reset_time"
)


def _update_snapshot(*, upgrade: bool) -> None:
    definition = (
        op.get_bind()
        .execute(sa.text("SELECT pg_get_functiondef('public.build_history_snapshot_v1(bigint)'::regprocedure)"))
        .scalar_one()
    )
    # Existing history readers use the original JSON field names.
    for old, new in ((_OLD_DOOR, _NEW_DOOR), (_OLD_ENTRANCE, _NEW_ENTRANCE)):
        source, target = (old, new) if upgrade else (new, old)
        if definition.count(source) != 1:
            msg = "Unexpected definition of build_history_snapshot_v1"
            raise RuntimeError(msg)
        definition = definition.replace(source, target)
    op.execute(definition)


def upgrade() -> None:
    for old, new in _RENAMES.items():
        op.alter_column("entrances", old, new_column_name=new)
    for name in _RESET_COLUMNS:
        op.add_column("entrances", sa.Column(name, sa.BigInteger()))
    # Backfill existing measurements without generating build edits.
    op.execute("ALTER TABLE entrances DISABLE TRIGGER USER")
    op.execute("""
        UPDATE entrances e
        SET opening_reset_time = v.opening_reset_time, closing_reset_time = v.closing_reset_time
        FROM door_timing_variants v
        WHERE v.build_id = e.build_id AND v.label = 'default'
          AND (v.opening_reset_time IS NOT NULL OR v.closing_reset_time IS NOT NULL)
    """)
    op.execute("ALTER TABLE entrances ENABLE TRIGGER USER")
    _update_snapshot(upgrade=True)


def downgrade() -> None:
    op.execute("LOCK TABLE entrances, door_timing_variants IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (
                SELECT FROM entrances e
                LEFT JOIN door_timing_variants v ON v.build_id = e.build_id AND v.label = 'default'
                WHERE (e.opening_reset_time, e.closing_reset_time)
                    IS DISTINCT FROM (v.opening_reset_time, v.closing_reset_time)
            ) THEN
                RAISE EXCEPTION 'Cannot downgrade while entrance reset timings differ from the default door variant';
            END IF;
        END $$;
    """)
    for old, new in _RENAMES.items():
        op.alter_column("entrances", new, new_column_name=old)
    _update_snapshot(upgrade=False)
    for name in _RESET_COLUMNS:
        op.drop_column("entrances", name)
