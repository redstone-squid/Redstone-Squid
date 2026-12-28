"""Store a trapdoor as a skydoor with the Full Trapdoor restriction.

Revision ID: 7c1e5a90d3f6
Revises: b52c8e4f1d07
Create Date: 2026-12-28 22:00:00
"""

import hashlib
import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "7c1e5a90d3f6"
down_revision: str | Sequence[str] | None = "b52c8e4f1d07"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# Set to True only if the previous release can still read and write this schema.
compatible_with_parent = False


def upgrade() -> None:
    connection = op.get_bind()
    trapdoor = connection.scalar(sa.text("SELECT id FROM tag_definitions WHERE stable_key = 'full_trapdoor'"))
    if trapdoor is None and connection.scalar(
        sa.text("SELECT EXISTS (SELECT FROM doors WHERE orientation = 'Trapdoor')")
    ):
        msg = "Sync the official tags before this migration, so trapdoors can take the Full Trapdoor restriction."
        raise RuntimeError(msg)
    _order_categories(restrictions="cardinality(restriction_ids) - trapdoor::integer", add_trapdoor=True)
    if trapdoor is None:
        return

    _begin_edit("store_trapdoors_as_restricted_skydoors")
    connection.execute(
        sa.text("""
            INSERT INTO build_tag_assignments (build_id, tag_id, value_type, origin)
            SELECT build_id, :trapdoor, 'none', 'legacy_import' FROM doors WHERE orientation = 'Trapdoor'
            ON CONFLICT DO NOTHING
        """),
        {"trapdoor": trapdoor},
    )
    op.execute("UPDATE doors SET orientation = 'Skydoor' WHERE orientation = 'Trapdoor'")
    _finish_edit()
    # Moving the categories instead of recomputing them keeps each record's ID and history.
    connection.execute(
        sa.text("""
            UPDATE record_categories
            SET orientation = 'Skydoor', trapdoor = true,
                restriction_ids = ARRAY(SELECT unnest(restriction_ids || CAST(:trapdoor AS bigint)) ORDER BY 1)
            WHERE orientation = 'Trapdoor'
        """),
        {"trapdoor": trapdoor},
    )
    for query_id, document in _region_queries("Trapdoor"):
        document["orientation"] = "Skydoor"
        document["restriction_ids"].append(trapdoor)
        _save_region_query(query_id, document)
    _queue_record_search(trapdoor)


def downgrade() -> None:
    connection = op.get_bind()
    trapdoor = connection.scalar(sa.text("SELECT id FROM tag_definitions WHERE stable_key = 'full_trapdoor'"))
    if trapdoor is not None:
        _begin_edit("store_trapdoors_as_an_orientation")
        connection.execute(
            sa.text("""
                UPDATE doors SET orientation = 'Trapdoor'
                WHERE orientation = 'Skydoor' AND EXISTS (
                    SELECT FROM build_tag_assignments a WHERE a.build_id = doors.build_id AND a.tag_id = :trapdoor
                )
            """),
            {"trapdoor": trapdoor},
        )
        connection.execute(
            sa.text("""
                DELETE FROM build_tag_assignments a USING doors d
                WHERE a.build_id = d.build_id AND a.tag_id = :trapdoor AND d.orientation = 'Trapdoor'
            """),
            {"trapdoor": trapdoor},
        )
        _finish_edit()
        _queue_record_search(trapdoor)
        connection.execute(
            sa.text("""
                UPDATE record_categories
                SET orientation = 'Trapdoor', restriction_ids = array_remove(restriction_ids, CAST(:trapdoor AS bigint))
                WHERE trapdoor AND orientation = 'Skydoor'
            """),
            {"trapdoor": trapdoor},
        )
        for query_id, document in _region_queries("Skydoor"):
            if trapdoor in document["restriction_ids"]:
                document["orientation"] = "Trapdoor"
                document["restriction_ids"].remove(trapdoor)
                _save_region_query(query_id, document)
    _order_categories(restrictions="cardinality(restriction_ids)", add_trapdoor=False)


def _order_categories(*, restrictions: str, add_trapdoor: bool) -> None:
    op.execute("ALTER TABLE record_categories DROP COLUMN catalogue_order")
    if add_trapdoor:
        op.execute("ALTER TABLE record_categories ADD COLUMN trapdoor boolean DEFAULT false NOT NULL")
        op.execute("""
            COMMENT ON COLUMN record_categories.trapdoor IS
            'Whether `restriction_ids` holds the trapdoor restriction, which people see as a door type.'
        """)
    else:
        op.execute("ALTER TABLE record_categories DROP COLUMN trapdoor")
    op.execute(f"""
        ALTER TABLE record_categories ADD COLUMN catalogue_order text GENERATED ALWAYS AS (
            lpad(({restrictions})::text, 10, '0')
            || lpad(coalesce(coalesce(door_width, extender_length)::text, '9999999999'), 10, '0')
            || lpad(coalesce(door_height::text, '9999999999'), 10, '0')
            || lpad(coalesce(door_depth, 1)::text, 10, '0')
        ) STORED
    """)
    besides = " besides trapdoor" if add_trapdoor else ""
    op.execute(f"""
        COMMENT ON COLUMN record_categories.catalogue_order IS
        'Fewer restrictions{besides} first, then smaller openings or lengths; fixed width for string cursors.'
    """)


def _begin_edit(source: str) -> None:
    op.get_bind().execute(
        sa.text("""
            SELECT begin_build_edit(jsonb_build_object(
                'operation', 'recalculation', 'source', CAST(:source AS text),
                'actor_system', 'migration', 'operation_id', gen_random_uuid()
            ))
        """),
        {"source": source},
    )


def _finish_edit() -> None:
    op.execute("SELECT close_build_edit()")
    # Write the edit history now, since its pending triggers would block later table changes.
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")


def _queue_record_search(trapdoor: int) -> None:
    """Index trapdoor records and ranges again, since recomputing skips the unchanged ones."""
    op.get_bind().execute(
        sa.text("""
            SELECT enqueue_title_search(ARRAY(
                SELECT t.id FROM record_timeline_titles t JOIN record_categories c ON c.id = t.category_id
                WHERE CAST(:trapdoor AS bigint) = ANY(c.restriction_ids)
            )), upsert_search_projection_requests('span', ARRAY(
                SELECT s.id::text FROM door_span_records s JOIN door_region_queries q ON q.id = s.query_id
                WHERE q.identity_document->'restriction_ids' @> to_jsonb(CAST(:trapdoor AS bigint))
            ), 'upsert')
        """),
        {"trapdoor": trapdoor},
    )


def _region_queries(orientation: str) -> list[tuple[int, dict]]:
    rows = op.get_bind().execute(
        sa.text("""
            SELECT id, identity_document FROM door_region_queries
            WHERE identity_document->>'orientation' = :orientation
        """),
        {"orientation": orientation},
    )
    return [(query_id, document) for query_id, document in rows]


def _save_region_query(query_id: int, document: dict) -> None:
    # The key is a digest of the document, as `DoorRecordQuery.key` computes it.
    for field in ("type_ids", "restriction_ids", "restriction_values"):
        document[field] = sorted(document[field])
    key = hashlib.sha256(json.dumps(document, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    op.get_bind().execute(
        sa.text("""
            UPDATE door_region_queries SET identity_key = :key, identity_document = CAST(:document AS jsonb)
            WHERE id = :id
        """),
        {"key": key, "document": json.dumps(document), "id": query_id},
    )
