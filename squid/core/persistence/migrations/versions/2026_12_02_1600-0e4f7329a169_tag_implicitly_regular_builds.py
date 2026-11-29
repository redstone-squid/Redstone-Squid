"""Give doors and extenders without a pattern the Regular tag they are titled with.

Record categories call a door with no pattern tags Regular, but key it apart from doors that
carry the tag, so one title named two records. The bot already adds Regular when it saves a
build; this backfills builds saved before it did. Builds with an unresolved pattern keep no
type, and so do extenders whose legacy extender_type names another type.
"""

from alembic import op

revision = "0e4f7329a169"
down_revision = "7a3c9e2b5d41"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A backfill is not an edit anyone made, so it records no build history. The build change
    # trigger stays on and queues each build's records for recomputation.
    op.execute("ALTER TABLE build_tag_assignments DISABLE TRIGGER build_tag_assignments_capture_edit")
    op.execute("""
        WITH regular AS (
            -- Resolve "Regular" as the bot does: one approved pattern per build kind, by name or alias.
            SELECT a.build_kind, min(d.id) AS tag_id
            FROM tag_definitions d
            JOIN tag_applicabilities a ON a.tag_id = d.id
            LEFT JOIN tag_aliases alias ON alias.tag_id = d.id
            WHERE d.semantic_kind = 'pattern' AND d.value_type = 'none'
              AND d.moderation_status = 'approved' AND NOT d.withdrawn
              AND (d.normalized_name = 'regular' OR alias.normalized_alias = 'regular')
              AND a.build_kind IN ('Door', 'Extender')
            GROUP BY a.build_kind
            HAVING count(DISTINCT d.id) = 1
        )
        INSERT INTO build_tag_assignments (build_id, tag_id, value_type, origin, created_at, updated_at)
        SELECT b.id, regular.tag_id, 'none', 'inferred', now(), now()
        FROM builds b
        JOIN regular ON regular.build_kind = b.category
        LEFT JOIN extenders e ON e.build_id = b.id
        WHERE NOT EXISTS (
                SELECT FROM build_tag_assignments t
                JOIN tag_definitions d ON d.id = t.tag_id
                WHERE t.build_id = b.id AND d.semantic_kind = 'pattern'
            )
          AND coalesce(jsonb_array_length(b.extra_info -> 'unknown_patterns'), 0) = 0
          AND (e.extender_type IS NULL OR lower(e.extender_type) = 'regular')
        ON CONFLICT (build_id, tag_id) DO NOTHING
    """)
    op.execute("ALTER TABLE build_tag_assignments ENABLE TRIGGER build_tag_assignments_capture_edit")


def downgrade() -> None:
    # The bot assigns Regular as submitted, so inferred Regular assignments came from here.
    op.execute("ALTER TABLE build_tag_assignments DISABLE TRIGGER build_tag_assignments_capture_edit")
    op.execute("""
        DELETE FROM build_tag_assignments t
        USING tag_definitions d
        WHERE d.id = t.tag_id AND t.origin = 'inferred'
          AND d.semantic_kind = 'pattern' AND d.normalized_name = 'regular'
    """)
    op.execute("ALTER TABLE build_tag_assignments ENABLE TRIGGER build_tag_assignments_capture_edit")
