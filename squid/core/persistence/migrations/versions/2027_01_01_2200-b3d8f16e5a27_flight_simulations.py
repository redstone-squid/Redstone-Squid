"""Store what each engine measured of a flying machine."""

from alembic import op

revision = "b3d8f16e5a27"
down_revision = "7e2a94c0d1b6"
branch_labels = None
depends_on = None
compatible_with_parent = True

_OPERATIONS = ("capabilities", "analyze", "convert", "compare", "render", "render_video", "detect_door")


def _allow(operations: tuple[str, ...], kinds: tuple[str, ...]) -> None:
    for table, column, values in (
        ("schematic_jobs", "operation", operations),
        ("schematic_simulations", "kind", kinds),
    ):
        allowed = ", ".join(f"'{value}'" for value in values)
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT {table}_{column}_check")
        op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {table}_{column}_check CHECK ({column} IN ({allowed}))")


def upgrade() -> None:
    _allow((*_OPERATIONS, "detect_flight", "autostack"), ("door", "flight"))
    op.execute("""
        COMMENT ON COLUMN schematic_simulations.engine IS
        'The simulator, such as `nucleation` or `Java 26.3 (dryhb C)`. Each keeps its own result, so they can be compared.';
        COMMENT ON COLUMN schematic_simulations.engine_version IS
        'The simulator''s release or a digest of its code. Empty if it has neither.';
        COMMENT ON COLUMN schematic_simulations.result IS
        'A door''s timing with the control uses that reproduce it, or a flying machine''s movement modes.'
    """)


def downgrade() -> None:
    op.execute("DELETE FROM schematic_simulations WHERE kind = 'flight'")
    op.execute("DELETE FROM schematic_jobs WHERE operation = 'detect_flight'")
    _allow((*_OPERATIONS, "autostack"), ("door",))
    op.execute("""
        COMMENT ON COLUMN schematic_simulations.engine IS
        'The simulator, such as `nucleation`. Each keeps its own result, so they can be compared.';
        COMMENT ON COLUMN schematic_simulations.engine_version IS
        'The simulator''s release, written like `build_schematics.analyzer_version`.';
        COMMENT ON COLUMN schematic_simulations.result IS
        'For a door, its timing and the control uses that reproduce it.'
    """)
