"""Drop records from stored notifications that a broader record gained with them implies.

New notifications leave them out already; this applies `headline_titles` to the stored ones.
"""

from alembic import op

revision = "e7a41c9d5b20"
down_revision = "c91576e29a34"
branch_labels = None
depends_on = None
compatible_with_parent = True


def upgrade() -> None:
    op.execute(
        """
        WITH entry AS MATERIALIZED (
            SELECT n.id, e.position, e.value->>'base_title' AS criterion, e.value->>'version_id' AS scope,
                c.restriction_ids, c.restriction_values,
                md5(ROW(c.build_kind, c.edition, c.door_size, c.door_width, c.door_height, c.door_depth,
                    c.extender_length, c.orientation, c.type_ids, c.type_names)::text) AS shape
            FROM notifications n
            CROSS JOIN LATERAL jsonb_array_elements(n.payload->'records') WITH ORDINALITY AS e(value, position)
            JOIN record_timeline_titles t ON t.id = (e.value->>'title_id')::bigint
            JOIN record_categories c ON c.id = t.category_id
            WHERE n.kind = 'record_gained'
        ), implied AS (
            SELECT DISTINCT narrow.id, narrow.position
            FROM entry narrow
            JOIN entry broad ON broad.id = narrow.id
                AND broad.shape = narrow.shape
                AND broad.criterion = narrow.criterion
                AND broad.scope IS NOT DISTINCT FROM narrow.scope
                AND broad.restriction_ids <@ narrow.restriction_ids
                AND (broad.restriction_ids, broad.restriction_values)
                    <> (narrow.restriction_ids, narrow.restriction_values)
            WHERE NOT EXISTS (
                SELECT FROM jsonb_array_elements(broad.restriction_values) AS b
                WHERE NOT EXISTS (
                    SELECT FROM jsonb_array_elements(narrow.restriction_values) AS n
                    WHERE n->0 = b->0 AND n->1 = b->1 AND CASE b->>1
                        WHEN 'at_most' THEN (b->>2)::numeric >= (n->>2)::numeric
                        WHEN 'at_least' THEN (b->>2)::numeric <= (n->>2)::numeric
                        ELSE b->2 = n->2
                    END
                )
            )
        ), kept AS (
            SELECT n.id, jsonb_agg(e.value ORDER BY e.position) AS records
            FROM notifications n
            CROSS JOIN LATERAL jsonb_array_elements(n.payload->'records') WITH ORDINALITY AS e(value, position)
            WHERE n.id IN (SELECT id FROM implied)
                AND NOT EXISTS (SELECT FROM implied i WHERE i.id = n.id AND i.position = e.position)
            GROUP BY n.id
        )
        UPDATE notifications n
        SET payload = jsonb_set(n.payload, '{records}', kept.records)
        FROM kept
        WHERE kept.id = n.id
        """
    )


def downgrade() -> None:
    """The dropped records stay dropped; the ones kept imply them."""
