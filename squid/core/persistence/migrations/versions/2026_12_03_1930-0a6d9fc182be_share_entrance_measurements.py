"""Store door opening dimensions and timings on their parent entrances."""

import sqlalchemy as sa

from alembic import op

revision = "0a6d9fc182be"
down_revision = "8d3c51a079be"
branch_labels = None
depends_on = None

_COLUMNS = {
    "door_width": "integer",
    "door_height": "integer",
    "door_depth": "integer",
    "normal_opening_time": "bigint",
    "normal_closing_time": "bigint",
    "visible_opening_time": "bigint",
    "visible_closing_time": "bigint",
}

# Keep the keys in existing door snapshots. Capture measurements on standalone
# entrances separately, omitting the key on other builds as in earlier history.
_FUNCTION_CHANGES = {
    "public.build_history_snapshot_v1(bigint)": (
        (
            "FROM public.doors d WHERE",
            "FROM (SELECT e.*, door.orientation, door.parameterization FROM public.entrances e "
            "JOIN public.doors door USING (build_id)) d WHERE",
        ),
        (
            "'door_timing_variants', (",
            "'entrances', (SELECT to_jsonb(e) - 'build_id' FROM public.entrances e "
            "WHERE e.build_id = b.id AND b.category = 'Entrance'),\n    'door_timing_variants', (",
        ),
    ),
    "public.enforce_build_category_subtype()": (
        (
            "entrance_count + other_count = 1",
            "entrance_count + other_count = CASE WHEN build_category = 'Door' THEN 2 ELSE 1 END",
        ),
    ),
}


def _update_functions(*, upgrade: bool) -> None:
    bind = op.get_bind()
    for signature, replacements in _FUNCTION_CHANGES.items():
        definition = bind.execute(
            sa.text("SELECT pg_get_functiondef(CAST(:signature AS regprocedure))"), {"signature": signature}
        ).scalar_one()
        for old, new in replacements:
            source, target = (old, new) if upgrade else (new, old)
            if definition.count(source) != 1:
                msg = f"Unexpected definition of {signature}"
                raise RuntimeError(msg)
            definition = definition.replace(source, target)
        op.execute(definition)


def upgrade() -> None:
    op.execute("LOCK TABLE doors, entrances IN ACCESS EXCLUSIVE MODE")
    for name, kind in _COLUMNS.items():
        op.execute(f"ALTER TABLE entrances ADD COLUMN {name} {kind}")
    columns = ", ".join(("build_id", *_COLUMNS))
    # Moving existing facts is bookkeeping. Avoid edit history and deferred
    # category checks while doors are temporarily present in both representations.
    op.execute("ALTER TABLE entrances DISABLE TRIGGER USER")
    op.execute(f"INSERT INTO entrances ({columns}) SELECT {columns} FROM doors")
    op.execute("ALTER TABLE entrances ENABLE TRIGGER USER")
    op.drop_constraint("doors_build_id_fkey", "doors", type_="foreignkey")
    op.create_foreign_key("doors_build_id_fkey", "doors", "entrances", ["build_id"], ["build_id"], ondelete="CASCADE")
    _update_functions(upgrade=True)
    for name in _COLUMNS:
        op.drop_column("doors", name)
    op.execute("""
        CREATE TRIGGER entrances_enqueue_build_change AFTER INSERT OR DELETE OR UPDATE ON public.entrances
        FOR EACH ROW EXECUTE FUNCTION public.enqueue_build_change()
    """)


def downgrade() -> None:
    op.execute("LOCK TABLE doors, entrances IN ACCESS EXCLUSIVE MODE")
    # The old schema cannot represent measurements on standalone entrances.
    has_measurements = " OR ".join(f"e.{name} IS NOT NULL" for name in _COLUMNS)
    op.execute(f"""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM entrances e WHERE NOT EXISTS (SELECT FROM doors d WHERE d.build_id = e.build_id)
                       AND ({has_measurements})) THEN
                RAISE EXCEPTION 'Cannot downgrade while standalone entrances have measurements';
            END IF;
        END $$;
    """)
    op.execute("DROP TRIGGER entrances_enqueue_build_change ON entrances")
    op.drop_constraint("doors_build_id_fkey", "doors", type_="foreignkey")
    op.create_foreign_key("doors_build_id_fkey", "doors", "builds", ["build_id"], ["id"], ondelete="CASCADE")
    for name, kind in _COLUMNS.items():
        op.execute(f"ALTER TABLE doors ADD COLUMN {name} {kind}")
    op.execute("ALTER TABLE doors DISABLE TRIGGER USER")
    assignments = ", ".join(f"{name} = e.{name}" for name in _COLUMNS)
    op.execute(f"UPDATE doors d SET {assignments} FROM entrances e WHERE e.build_id = d.build_id")
    op.execute("ALTER TABLE doors ENABLE TRIGGER USER")
    op.execute("ALTER TABLE entrances DISABLE TRIGGER USER")
    op.execute("DELETE FROM entrances e USING doors d WHERE d.build_id = e.build_id")
    op.execute("ALTER TABLE entrances ENABLE TRIGGER USER")
    _update_functions(upgrade=False)
    for name in _COLUMNS:
        op.drop_column("entrances", name)
