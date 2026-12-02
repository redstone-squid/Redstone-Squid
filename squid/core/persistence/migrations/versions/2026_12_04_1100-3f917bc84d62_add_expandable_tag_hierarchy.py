"""Add the expandable restriction hierarchy."""

from alembic import op

revision = "3f917bc84d62"
down_revision = "6a9412c2d0b1"
branch_labels = None
depends_on = None


def _set_relation_kinds(kinds: str) -> None:
    op.drop_constraint("tag_relations_kind_check", "tag_relations", type_="check")
    op.create_check_constraint("tag_relations_kind_check", "tag_relations", f"relation_kind IN ({kinds})")


def upgrade() -> None:
    _set_relation_kinds("'implies', 'incompatible', 'is_a'")
    op.execute("""
        WITH new_tags AS (
            INSERT INTO tag_definitions (
                stable_key, display_name, normalized_name, authority, semantic_kind, restriction_type, value_type,
                record_operator, render_template, title_rank, moderation_status
            )
            SELECT seed.key, seed.name, lower(seed.name), 'official', 'restriction', 'wiring-placement', 'none',
                   'present', '{name}', seed.rank, 'approved'
            FROM (VALUES
                ('expandable', 'Expandable', 25),
                ('finitely_expandable', 'Finitely Expandable', 24),
                ('infinitely_expandable', 'Infinitely Expandable', 23)
            ) AS seed(key, name, rank)
            WHERE NOT EXISTS (
                SELECT 1 FROM tag_definitions AS existing
                WHERE existing.stable_key = seed.key
                   OR (existing.authority = 'official' AND existing.semantic_kind = 'restriction'
                       AND existing.normalized_name = lower(seed.name))
            )
            RETURNING id
        )
        INSERT INTO tag_applicabilities (tag_id, build_kind)
        SELECT id, 'Door' FROM new_tags
    """)
    op.execute("""
        WITH expansion_tags AS (
            SELECT id, stable_key, normalized_name
            FROM tag_definitions
            WHERE authority = 'official' AND semantic_kind = 'restriction' AND value_type = 'none'
        )
        INSERT INTO tag_relations (source_tag_id, relation_kind, target_tag_id)
        SELECT child.id, 'is_a', parent.id
        FROM expansion_tags AS child
        CROSS JOIN expansion_tags AS parent
        WHERE (child.stable_key IN ('finitely_expandable', 'infinitely_expandable')
               OR child.normalized_name IN ('finitely expandable', 'infinitely expandable'))
          AND (parent.stable_key = 'expandable' OR parent.normalized_name = 'expandable')
          AND child.id <> parent.id
    """)


def downgrade() -> None:
    # Preserve the definitions, which may have been assigned to builds since the upgrade.
    op.execute("DELETE FROM tag_relations WHERE relation_kind = 'is_a'")
    _set_relation_kinds("'implies', 'incompatible'")
