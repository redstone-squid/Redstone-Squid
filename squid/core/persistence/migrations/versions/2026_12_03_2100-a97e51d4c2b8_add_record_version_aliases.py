"""Store edition-specific aliases for concrete record releases."""

from alembic import op

revision = "a97e51d4c2b8"
down_revision = "7b6dc92e4fa1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE versions ADD CONSTRAINT versions_edition_id_key UNIQUE (edition, id);
        CREATE TABLE record_version_aliases (
            edition text NOT NULL,
            name text NOT NULL,
            version_id smallint,
            CONSTRAINT record_version_aliases_pkey PRIMARY KEY (edition, name),
            CONSTRAINT record_version_aliases_edition_check CHECK (edition IN ('Java', 'Bedrock')),
            CONSTRAINT record_version_aliases_name_check CHECK (name ~ '^[a-z][a-z0-9_-]{0,63}$' AND name <> 'all_time'),
            CONSTRAINT record_version_aliases_target_check CHECK (version_id IS NOT NULL OR name = 'up_to_date'),
            CONSTRAINT record_version_aliases_version_fkey FOREIGN KEY (edition, version_id)
                REFERENCES versions (edition, id) ON DELETE RESTRICT
        );
        COMMENT ON TABLE record_version_aliases IS 'Edition-specific shortcuts to concrete releases.';
        INSERT INTO record_version_aliases (edition, name, version_id)
        VALUES
            ('Java', 'up_to_date', (SELECT current_version_id FROM record_settings WHERE id = 1)),
            ('Bedrock', 'up_to_date', (SELECT bedrock_version_id FROM record_settings WHERE id = 1));
        DROP TABLE record_settings;
    """)


def downgrade() -> None:
    op.execute("""
        CREATE TABLE record_settings (
            id smallint PRIMARY KEY,
            current_version_id smallint REFERENCES versions (id) ON DELETE RESTRICT,
            bedrock_version_id smallint REFERENCES versions (id) ON DELETE RESTRICT,
            revision bigint NOT NULL DEFAULT 0,
            CONSTRAINT record_settings_singleton_check CHECK (id = 1),
            CONSTRAINT record_settings_revision_check CHECK (revision >= 0)
        );
        COMMENT ON TABLE record_settings IS 'The shared current Minecraft version, independent of published runs.';
        INSERT INTO record_settings (id, current_version_id, bedrock_version_id)
        VALUES (
            1,
            (SELECT version_id FROM record_version_aliases WHERE edition = 'Java' AND name = 'up_to_date'),
            (SELECT version_id FROM record_version_aliases WHERE edition = 'Bedrock' AND name = 'up_to_date')
        );
        DROP TABLE record_version_aliases;
        ALTER TABLE versions DROP CONSTRAINT versions_edition_id_key;
    """)
