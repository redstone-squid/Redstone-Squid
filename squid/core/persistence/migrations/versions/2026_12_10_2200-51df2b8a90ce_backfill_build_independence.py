"""Backfill location and direction independence before retiring the default tags."""

from alembic import op

revision = "51df2b8a90ce"
down_revision = "a1b7c901ed34"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SELECT pg_advisory_xact_lock(hashtextextended('official-tag-sync', 0))")

    # Alembic runs before the official tag sync, including on databases that never ran it.
    op.execute("""
        INSERT INTO tag_definitions (
            stable_key, display_name, normalized_name, authority, semantic_kind, restriction_type,
            value_type, record_operator, render_template, title_rank, moderation_status
        )
        SELECT key, name, lower(name), 'official', 'restriction', 'miscellaneous',
            'none', 'present', '{name}', rank, 'approved'
        FROM (VALUES
            ('not_locational', 'Not Locational', 1),
            ('not_directional', 'Not Directional', NULL)
        ) AS missing(key, name, rank)
        WHERE EXISTS (SELECT FROM builds)
          AND NOT EXISTS (SELECT FROM tag_definitions WHERE stable_key = missing.key)
    """)

    op.execute("""
        INSERT INTO tag_applicabilities (tag_id, build_kind)
        SELECT tag.id, kind
        FROM tag_definitions tag
        CROSS JOIN (VALUES ('Door'), ('Entrance'), ('Extender'), ('Other'), ('Utility')) AS kinds(kind)
        WHERE tag.stable_key IN ('not_locational', 'not_directional')
        ON CONFLICT (tag_id, build_kind) DO NOTHING
    """)

    # Keep the queues active so search, records and Discord pick up the changed assignments.
    op.execute("ALTER TABLE build_tag_assignments DISABLE TRIGGER build_tag_assignments_capture_edit")
    op.execute("""
        WITH axes (independent_key, assigned_keys, unresolved_names) AS (
            VALUES
                ('not_locational', ARRAY['not_locational', 'locational', 'locational_with_fixes'],
                    ARRAY['not locational', 'locational', 'loc', 'locational with fixes']),
                ('not_directional', ARRAY['not_directional', 'directional', 'directional_with_fixes'],
                    ARRAY['not directional', 'directional', 'dir', 'directional with fixes'])
        )
        INSERT INTO build_tag_assignments (build_id, tag_id, value_type, origin)
        SELECT b.id, independent.id, 'none', 'inferred'
        FROM builds b
        CROSS JOIN axes
        JOIN tag_definitions independent ON independent.stable_key = axes.independent_key
        WHERE NOT EXISTS (
            SELECT FROM build_tag_assignments assignment
            JOIN tag_definitions tag ON tag.id = assignment.tag_id
            WHERE assignment.build_id = b.id AND tag.stable_key = ANY (axes.assigned_keys)
        )
        AND NOT EXISTS (
            SELECT FROM jsonb_each(coalesce(b.extra_info -> 'unknown_restrictions', '{}'::jsonb)) field
            CROSS JOIN LATERAL jsonb_array_elements_text(field.value) AS unresolved(name)
            WHERE lower(btrim(regexp_replace(unresolved.name, '[[:space:]]+', ' ', 'g')))
                = ANY (axes.unresolved_names)
        )
        ORDER BY b.id, independent.id
        ON CONFLICT (build_id, tag_id) DO NOTHING
    """)
    op.execute("""
        DELETE FROM build_tag_assignments assignment
        USING tag_definitions tag
        WHERE assignment.tag_id = tag.id AND tag.stable_key IN ('locational', 'directional')
    """)
    op.execute("ALTER TABLE build_tag_assignments ENABLE TRIGGER build_tag_assignments_capture_edit")

    op.execute("""
        UPDATE tag_definitions SET moderation_status = 'archived', archived_at = now(), updated_at = now()
        WHERE stable_key IN ('locational', 'directional') AND moderation_status <> 'archived'
    """)


def downgrade() -> None:
    # The default is now implicit. Restoring explicit tags would require guessing which builds had them.
    pass
