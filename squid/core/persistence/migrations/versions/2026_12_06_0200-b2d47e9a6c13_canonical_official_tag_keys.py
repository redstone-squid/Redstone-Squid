"""Give imported official tags the stable keys code refers to them by.

The legacy tag import keyed tags as `legacy_restriction_<id>` and `legacy_pattern_<id>`, so
rules keyed on `full_tileable` or `full_floor_hipster` never matched them. Each such tag takes the
key its name spells, as the seed data does, unless another tag already holds that key.

The rules make Vault an alias of Dual Funnel, so "dual funnel" now resolves to the Vault tag where
no separate Dual Funnel tag exists.
"""

from alembic import op

revision = "b2d47e9a6c13"
down_revision = "e3b8c5a1d974"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(r"""
        WITH named AS (
            SELECT id, trim(BOTH '_' FROM regexp_replace(normalized_name, '[^a-z0-9]+', '_', 'g')) AS key
            FROM tag_definitions
            WHERE stable_key ~ '^legacy_(restriction|pattern)_[0-9]+$'
        ),
        ranked AS (
            SELECT id, key, row_number() OVER (PARTITION BY key ORDER BY id) AS position FROM named
        )
        UPDATE tag_definitions AS tag
        SET stable_key = ranked.key
        FROM ranked
        WHERE tag.id = ranked.id
          AND ranked.position = 1
          AND ranked.key ~ '^[a-z]'
          AND NOT EXISTS (SELECT 1 FROM tag_definitions AS other WHERE other.stable_key = ranked.key)
    """)
    op.execute("""
        INSERT INTO tag_aliases (tag_id, alias, normalized_alias)
        SELECT id, 'dual funnel', 'dual funnel'
        FROM tag_definitions
        WHERE stable_key = 'vault'
          AND NOT EXISTS (SELECT 1 FROM tag_definitions WHERE normalized_name = 'dual funnel')
        ON CONFLICT DO NOTHING
    """)
    # Build and record titles now apply the key-based rules to these tags.
    op.execute("SELECT public.upsert_search_projection_request('build', id::text, 'upsert') FROM builds")


def downgrade() -> None:
    # The legacy keys carried only an import-time ID, which nothing reads, so they are not restored.
    op.execute("""
        DELETE FROM tag_aliases
        USING tag_definitions
        WHERE tag_aliases.tag_id = tag_definitions.id
          AND tag_definitions.stable_key = 'vault'
          AND tag_aliases.normalized_alias = 'dual funnel'
    """)
