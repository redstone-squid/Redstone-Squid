"""Store the restrictions assumed by each reader as a set of IDs."""

from alembic import op

revision = "a3c1b02f75d9"
down_revision = "7ba809ca412f"
branch_labels = None
depends_on = None

_TABLES = ("accounts", "runtime_settings", "discord_title_preferences")
_SLIME = """authority = 'official' AND semantic_kind = 'restriction' AND value_type = 'none'
          AND (stable_key = 'no_slime_blocks' OR normalized_name IN ('no slime blocks', 'no slime', 'slimeless'))"""


def upgrade() -> None:
    op.execute("ALTER TABLE runtime_settings ALTER COLUMN title_baseline DROP DEFAULT")
    for table in _TABLES:
        op.execute(f"""ALTER TABLE {table} ALTER COLUMN title_baseline TYPE bigint[]
            USING CASE WHEN title_baseline IS NULL THEN NULL WHEN title_baseline = 0 THEN '{{}}'::bigint[]
                       ELSE ARRAY[title_baseline] END""")
    op.execute("ALTER TABLE runtime_settings ALTER COLUMN title_baseline SET DEFAULT '{}'")
    op.execute(
        f"UPDATE tag_definitions SET opposite_names = ARRAY['Slime Allowed'] WHERE {_SLIME}"
        " AND opposite_names = ARRAY['Slimeful', 'Uses Slime']"
    )

    # Previously published cards inferred an exception from every missing build tag.
    op.execute("""
        SELECT public.upsert_discord_sync_request(resource_kind, resource_key, 'refresh')
        FROM (
            SELECT DISTINCT resource_kind, resource_key FROM discord_posts
            WHERE resource_kind IN ('build', 'vote_session') AND suppressed_at IS NULL
              AND EXISTS (SELECT FROM runtime_settings WHERE cardinality(title_baseline) > 0)
            ORDER BY resource_kind, resource_key
        ) AS live_posts
    """)


def downgrade() -> None:
    op.execute("ALTER TABLE runtime_settings ALTER COLUMN title_baseline DROP DEFAULT")
    for table in _TABLES:
        # Refuse a lossy downgrade if anyone has already saved a multi-restriction convention.
        op.execute(f"ALTER TABLE {table} ADD CONSTRAINT single_title_baseline CHECK (cardinality(title_baseline) <= 1)")
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT single_title_baseline")
        op.execute(f"""ALTER TABLE {table} ALTER COLUMN title_baseline TYPE bigint
            USING CASE WHEN title_baseline IS NULL THEN NULL ELSE coalesce(title_baseline[1], 0) END""")
    op.execute("ALTER TABLE runtime_settings ALTER COLUMN title_baseline SET DEFAULT 0")
    op.execute(
        f"UPDATE tag_definitions SET opposite_names = ARRAY['Slimeful', 'Uses Slime'] WHERE {_SLIME}"
        " AND opposite_names = ARRAY['Slime Allowed']"
    )
