"""Replace single-input simulation evidence with a door's timed opening and closing."""

from alembic import op

revision = "5c9e1f70ab34"
down_revision = "9d4c7b21e6a8"
branch_labels = None
depends_on = None
compatible_with_parent = False


def _rename_job_operation(old: str, new: str) -> None:
    operations = ("capabilities", "analyze", "convert", "compare", "render", "render_video", new, "autostack")
    allowed = ", ".join(f"'{operation}'" for operation in operations)
    op.execute("ALTER TABLE schematic_jobs DROP CONSTRAINT schematic_jobs_operation_check")
    op.execute(f"UPDATE schematic_jobs SET operation = '{new}' WHERE operation = '{old}'")
    op.execute(
        f"ALTER TABLE schematic_jobs ADD CONSTRAINT schematic_jobs_operation_check CHECK (operation IN ({allowed}))"
    )


def upgrade() -> None:
    # The old evidence timed every piston in the build, not the door. Reanalyzing files measures them again.
    op.execute("ALTER TABLE build_schematics DROP COLUMN simulation_evidence, ADD COLUMN door_cycle jsonb")
    op.execute("""
        COMMENT ON COLUMN build_schematics.door_cycle IS
        'Simulated door timing and the control uses behind it. It never changes the build''s declared timing.'
    """)
    _rename_job_operation("simulate", "detect_door")


def downgrade() -> None:
    op.execute("ALTER TABLE build_schematics DROP COLUMN door_cycle, ADD COLUMN simulation_evidence jsonb")
    _rename_job_operation("detect_door", "simulate")
