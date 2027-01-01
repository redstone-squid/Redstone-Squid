"""Store simulation results by engine, apart from the schematic they ran."""

from alembic import op

revision = "7e2a94c0d1b6"
down_revision = "5c9e1f70ab34"
branch_labels = None
depends_on = None
compatible_with_parent = False


def upgrade() -> None:
    op.execute("""
        CREATE TABLE schematic_simulations (
            schematic_id bigint NOT NULL
                CONSTRAINT schematic_simulations_schematic_id_fkey REFERENCES build_schematics (id) ON DELETE CASCADE,
            kind text NOT NULL CONSTRAINT schematic_simulations_kind_check CHECK (kind IN ('door')),
            engine text NOT NULL,
            engine_version text NOT NULL,
            result jsonb NOT NULL,
            PRIMARY KEY (schematic_id, kind, engine)
        );

        COMMENT ON TABLE schematic_simulations IS
        'What one engine observed when it ran an attached schematic. It never changes what the build declares.';
        COMMENT ON COLUMN schematic_simulations.kind IS
        'What the run was read as, which decides the shape of `result`.';
        COMMENT ON COLUMN schematic_simulations.engine IS
        'The simulator, such as `nucleation`. Each keeps its own result, so they can be compared.';
        COMMENT ON COLUMN schematic_simulations.engine_version IS
        'The simulator''s release, written like `build_schematics.analyzer_version`.';
        COMMENT ON COLUMN schematic_simulations.result IS
        'For a door, its timing and the control uses that reproduce it.';

        INSERT INTO schematic_simulations (schematic_id, kind, engine, engine_version, result)
        SELECT id, 'door', 'nucleation', analyzer_version, door_cycle
        FROM build_schematics WHERE door_cycle IS NOT NULL;

        ALTER TABLE build_schematics DROP COLUMN door_cycle
    """)


def downgrade() -> None:
    op.execute("""
        ALTER TABLE build_schematics ADD COLUMN door_cycle jsonb;
        COMMENT ON COLUMN build_schematics.door_cycle IS
        'Simulated door timing and the control uses behind it. It never changes the build''s declared timing.';

        UPDATE build_schematics SET door_cycle = s.result
        FROM schematic_simulations s
        WHERE s.schematic_id = build_schematics.id AND s.kind = 'door' AND s.engine = 'nucleation';

        DROP TABLE schematic_simulations
    """)
