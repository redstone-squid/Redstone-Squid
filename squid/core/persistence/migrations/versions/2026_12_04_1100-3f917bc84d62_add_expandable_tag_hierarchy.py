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
    op.execute("DELETE FROM tag_relations WHERE relation_kind = 'is_a'")
    _set_relation_kinds("'implies', 'incompatible'")
