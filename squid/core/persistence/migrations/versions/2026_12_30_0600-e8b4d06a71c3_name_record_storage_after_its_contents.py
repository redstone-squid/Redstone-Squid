"""Name record storage after what it holds.

A record's row was called a title and its title a title definition. Multi-size records were span
records, tag IDs that identify a pattern were type IDs, and the periodic audit was a backstop.

Of the three materialization sources nothing wrote `seeded`, and only `public_lookup` was read, so
one flag replaces them.

Revision ID: e8b4d06a71c3
Revises: d3a7f1c58e20
Create Date: 2026-12-30 06:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e8b4d06a71c3"
down_revision: str | Sequence[str] | None = "d3a7f1c58e20"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# Set to True only if the previous release can still read and write this schema.
compatible_with_parent = False

_TABLES = (
    ("record_timeline_titles", "records"),
    ("title_definitions", "record_titles"),
    ("title_definition_tags", "record_title_tags"),
    ("door_span_records", "multi_size_records"),
    ("door_span_holders", "multi_size_record_holders"),
)
"""Old and new names. Everything below uses the new table names."""

_COLUMNS = (
    ("records", "base_title", "criterion"),
    ("record_titles", "title_id", "record_id"),
    ("record_title_tags", "definition_id", "title_id"),
    ("record_drift", "title_id", "record_id"),
    ("record_headlines", "title_id", "record_id"),
    ("record_recompute_queue", "title_id", "record_id"),
    ("record_timeline_current", "title_id", "record_id"),
    ("record_timeline_periods", "title_id", "record_id"),
    ("record_timeline_publications", "title_id", "record_id"),
    ("record_categories", "type_ids", "pattern_ids"),
    ("record_categories", "type_names", "pattern_names"),
)

_CONSTRAINTS = (
    ("records", "record_timeline_titles_pkey", "records_pkey"),
    ("records", "record_timeline_titles_identity", "records_identity"),
    ("records", "record_timeline_titles_category_id_fkey", "records_category_id_fkey"),
    ("record_titles", "title_definitions_pkey", "record_titles_pkey"),
    ("record_titles", "title_definitions_identity_key", "record_titles_identity_key"),
    ("record_titles", "title_definitions_rules_revision_id_fkey", "record_titles_rules_revision_id_fkey"),
    ("record_titles", "title_definitions_title_id_fkey", "record_titles_record_id_fkey"),
    ("record_title_tags", "title_definition_tags_pkey", "record_title_tags_pkey"),
    ("record_title_tags", "title_definition_tags_kind_check", "record_title_tags_kind_check"),
    ("record_title_tags", "title_definition_tags_definition_id_fkey", "record_title_tags_title_id_fkey"),
    ("record_title_tags", "title_definition_tags_tag_id_fkey", "record_title_tags_tag_id_fkey"),
    ("multi_size_records", "door_span_records_pkey", "multi_size_records_pkey"),
    ("multi_size_records", "door_span_records_identity_key", "multi_size_records_identity_key"),
    ("multi_size_records", "door_span_records_depth_check", "multi_size_records_depth_check"),
    ("multi_size_records", "door_span_records_size_check", "multi_size_records_size_check"),
    ("multi_size_records", "door_span_records_query_id_fkey", "multi_size_records_query_id_fkey"),
    ("multi_size_record_holders", "door_span_holders_pkey", "multi_size_record_holders_pkey"),
    ("multi_size_record_holders", "door_span_holders_record_id_fkey", "multi_size_record_holders_record_id_fkey"),
    ("record_drift", "record_drift_title_id_fkey", "record_drift_record_id_fkey"),
    ("record_headlines", "record_headlines_title_id_fkey", "record_headlines_record_id_fkey"),
    ("record_recompute_queue", "record_recompute_queue_title_id_fkey", "record_recompute_queue_record_id_fkey"),
    ("record_timeline_current", "record_timeline_current_title_id_fkey", "record_timeline_current_record_id_fkey"),
    ("record_timeline_periods", "record_timeline_periods_title_id_fkey", "record_timeline_periods_record_id_fkey"),
    (
        "record_timeline_publications",
        "record_timeline_publications_title_id_fkey",
        "record_timeline_publications_record_id_fkey",
    ),
)

_INDEXES = (
    ("title_definitions_latest_idx", "record_titles_latest_idx"),
    ("title_definition_tags_lookup_idx", "record_title_tags_lookup_idx"),
    ("door_span_holders_build_idx", "multi_size_record_holders_build_idx"),
    ("record_drift_title_idx", "record_drift_record_idx"),
    ("record_recompute_queue_title_idx", "record_recompute_queue_record_idx"),
    ("ix_record_headlines_title_id", "ix_record_headlines_record_id"),
    ("record_timeline_publications_title_time_idx", "record_timeline_publications_record_time_idx"),
)

_SEQUENCES = (
    ("record_timeline_titles_id_seq", "records_id_seq"),
    ("title_definitions_id_seq", "record_titles_id_seq"),
    ("door_span_records_id_seq", "multi_size_records_id_seq"),
)


_COMMENTS = (
    (
        "records",
        "id",
        "Titles that existed before the merge keep their all-time record's ID.",
        "Records that existed before releases were merged keep their all-time record's ID.",
    ),
    (
        "records",
        "fingerprint",
        "A digest of the title's periods, empty while it has none.",
        "A digest of the record's periods, empty while it has none.",
    ),
    (
        "records",
        "input_generation",
        "The input generation that last published the title's category; older batches leave it alone.",
        "The input generation that last published the record's category; older batches leave it alone.",
    ),
    (
        "record_titles",
        None,
        "The wording of one stable record title under a rules revision.",
        "The wording of one record under a rules revision.",
    ),
    (
        "record_title_tags",
        None,
        "A tag required by a record definition.",
        "A restriction the record requires, in the order its title names them.",
    ),
    (
        "record_categories",
        "pattern_names",
        "Legacy extender types stored by name; empty when `type_ids` names them.",
        "Legacy extender types stored by name; empty when `pattern_ids` names them.",
    ),
    (
        "record_drift",
        None,
        "A title's scope a backstop recompute changed although no queued change explained it.",
        "A record's scope an audit recompute changed although no queued change explained it.",
    ),
    (
        "record_drift",
        "published",
        "Holders, gaps and members before the backstop; empty for a retired record.",
        "Holders, gaps and members before the audit; empty for a retired record.",
    ),
    (
        "record_drift",
        "computed",
        "The same facts as the backstop computed them; empty when it retired the record.",
        "The same facts as the audit computed them; empty when it retired the record.",
    ),
    (
        "record_headlines",
        None,
        "Titles a build holds now without holding a broader one, in some scope.",
        "Records a build holds now without holding a broader one, in some scope.",
    ),
    (
        "record_timeline_publications",
        None,
        "A snapshot of the releases and outcomes shown for a title.",
        "A snapshot of the releases and outcomes shown for a record.",
    ),
    (
        "multi_size_record_holders",
        None,
        "A build that wins at least one opening of a current span record.",
        "A build that wins at least one opening of a current multi-size record.",
    ),
)
"""Table, column if any, and the old and new comment."""


def upgrade() -> None:
    for old, new in _TABLES:
        op.rename_table(old, new)
    for table, old, new in _COLUMNS:
        op.alter_column(table, old, new_column_name=new)
    for table, old, new in _CONSTRAINTS:
        op.execute(f"ALTER TABLE public.{table} RENAME CONSTRAINT {old} TO {new}")
    for old, new in _INDEXES:
        op.execute(f"ALTER INDEX public.{old} RENAME TO {new}")
    for old, new in _SEQUENCES:
        op.execute(f"ALTER SEQUENCE public.{old} RENAME TO {new}")

    op.add_column(
        "record_titles",
        sa.Column(
            "requested",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
            comment="Whether someone looked the category up, so rebuilds keep ranking it.",
        ),
    )
    op.execute("UPDATE public.record_titles SET requested = true WHERE materialization_source = 'public_lookup'")
    op.drop_column("record_titles", "materialization_source")

    _rename_target("backstop", "audit")
    _rename_document_keys(("type_ids", "pattern_ids"), ("title_id", "record_id"))
    op.execute("DROP FUNCTION public.enqueue_title_search(bigint[])")
    _create_search_functions(table="records", column="record_id", function="enqueue_record_search")
    for table, column, _, comment in _COMMENTS:
        _comment(table, column, comment)


def downgrade() -> None:
    for table, column, comment, _ in _COMMENTS:
        _comment(table, column, comment)
    op.execute("DROP FUNCTION public.enqueue_record_search(bigint[])")
    _rename_document_keys(("pattern_ids", "type_ids"), ("record_id", "title_id"))
    _rename_target("audit", "backstop")

    op.add_column(
        "record_titles",
        sa.Column("materialization_source", sa.Text(), nullable=False, server_default="eager"),
    )
    op.execute("UPDATE public.record_titles SET materialization_source = 'public_lookup' WHERE requested")
    op.create_check_constraint(
        "title_definitions_materialization_source_check",
        "record_titles",
        "materialization_source IN ('eager', 'seeded', 'public_lookup')",
    )
    op.drop_column("record_titles", "requested")

    for old, new in _SEQUENCES:
        op.execute(f"ALTER SEQUENCE public.{new} RENAME TO {old}")
    for old, new in _INDEXES:
        op.execute(f"ALTER INDEX public.{new} RENAME TO {old}")
    for table, old, new in _CONSTRAINTS:
        op.execute(f"ALTER TABLE public.{table} RENAME CONSTRAINT {new} TO {old}")
    for table, old, new in _COLUMNS:
        op.alter_column(table, new, new_column_name=old)
    for old, new in _TABLES:
        op.rename_table(new, old)
    _create_search_functions(table="record_timeline_titles", column="title_id", function="enqueue_title_search")


def _comment(table: str, column: str | None, comment: str) -> None:
    target = f"TABLE public.{table}" if column is None else f"COLUMN public.{table}.{column}"
    quoted = comment.replace("'", "''")
    op.execute(f"COMMENT ON {target} IS '{quoted}'")


def _rename_target(old: str, new: str) -> None:
    op.drop_constraint("record_recompute_queue_target_check", "record_recompute_queue", type_="check")
    op.execute(f"""
        UPDATE public.record_recompute_queue
        SET target = '{new}', scope_key = build_kind || ':' || '{new}'
        WHERE target = '{old}'
    """)
    op.create_check_constraint(
        "record_recompute_queue_target_check",
        "record_recompute_queue",
        f"target IN ('kind', '{new}', 'build', 'record') "
        "AND (build_id IS NOT NULL) = (target = 'build') AND (record_id IS NOT NULL) = (target = 'record')",
    )


def _rename_document_keys(query: tuple[str, str], notification: tuple[str, str]) -> None:
    """Rename a key in every stored door query, and in every record that a notification lists."""
    old, new = query
    op.execute(f"""
        UPDATE public.door_region_queries
        SET identity_document = (identity_document - '{old}')
            || jsonb_build_object('{new}', identity_document -> '{old}')
        WHERE identity_document ? '{old}'
    """)
    old, new = notification
    op.execute(f"""
        UPDATE public.notifications
        SET payload = jsonb_set(payload, '{{records}}', (
            SELECT coalesce(jsonb_agg(
                CASE WHEN entry ? '{old}'
                    THEN (entry - '{old}') || jsonb_build_object('{new}', entry -> '{old}')
                    ELSE entry
                END ORDER BY position
            ), '[]'::jsonb)
            FROM jsonb_array_elements(payload -> 'records') WITH ORDINALITY AS listed(entry, position)
        ))
        WHERE jsonb_typeof(payload -> 'records') = 'array'
    """)


def _create_search_functions(*, table: str, column: str, function: str) -> None:
    for definition in _SEARCH_FUNCTIONS:
        op.execute(
            definition.replace("public.records ", f"public.{table} ")
            .replace("record_id", column)
            .replace("enqueue_record_search", function)
        )


_SEARCH_FUNCTIONS = (
    """
CREATE FUNCTION public.enqueue_record_search(record_ids bigint[]) RETURNS void
    LANGUAGE sql
    AS $$
    SELECT public.upsert_search_projection_requests(
        'record',
        ARRAY(
            SELECT 'record:' || t.id::text
            FROM public.records t
            WHERE t.id = ANY(record_ids)
            UNION
            SELECT 'record:' || t.id::text || '@' || a.version_id::text
            FROM public.records t
            JOIN public.record_version_aliases a ON a.edition = t.edition AND a.version_id IS NOT NULL
            WHERE t.id = ANY(record_ids)
        ),
        'upsert'
    );
$$;
""",
    """
CREATE OR REPLACE FUNCTION public.enqueue_alias_search() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    editions text[];
    versions smallint[];
BEGIN
    IF TG_OP = 'INSERT' THEN
        SELECT array_agg(edition), array_agg(version_id) INTO editions, versions FROM new_rows;
    ELSIF TG_OP = 'DELETE' THEN
        SELECT array_agg(edition), array_agg(version_id) INTO editions, versions FROM old_rows;
    ELSE
        SELECT array_agg(moved.edition), array_agg(moved.version_id) INTO editions, versions
        FROM new_rows n
        JOIN old_rows o ON (o.edition, o.name) = (n.edition, n.name)
        CROSS JOIN LATERAL (VALUES (n.edition, n.version_id), (o.edition, o.version_id)) AS moved(edition, version_id)
        WHERE n.version_id IS DISTINCT FROM o.version_id;
    END IF;
    IF editions IS NULL THEN
        RETURN NULL;
    END IF;
    PERFORM public.upsert_search_projection_requests(
        'record',
        ARRAY(
            SELECT 'record:' || t.id::text || '@' || target.version_id::text
            FROM unnest(editions, versions) AS target(edition, version_id)
            JOIN public.records t ON t.edition = target.edition
            WHERE target.version_id IS NOT NULL
            UNION
            SELECT 'record:' || t.id::text
            FROM public.records t
            WHERE t.edition = ANY(editions)
        ),
        'upsert'
    );
    RETURN NULL;
END;
$$;
""",
    """
CREATE OR REPLACE FUNCTION public.enqueue_timeline_search() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        PERFORM public.enqueue_record_search(ARRAY(SELECT DISTINCT record_id FROM new_rows));
    ELSIF TG_OP = 'DELETE' THEN
        PERFORM public.enqueue_record_search(ARRAY(SELECT DISTINCT record_id FROM old_rows));
    ELSE
        PERFORM public.enqueue_record_search(ARRAY(SELECT record_id FROM new_rows UNION SELECT record_id FROM old_rows));
    END IF;
    RETURN NULL;
END;
$$;
""",
    """
CREATE OR REPLACE FUNCTION public.enqueue_dependent_record_search() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    kinds text[];
    keys text[];
BEGIN
    IF TG_OP = 'INSERT' THEN
        SELECT array_agg(resource_kind), array_agg(source_key) INTO kinds, keys FROM new_rows;
    ELSIF TG_OP = 'DELETE' THEN
        SELECT array_agg(resource_kind), array_agg(source_key) INTO kinds, keys FROM old_rows;
    ELSIF TG_TABLE_NAME = 'search_documents' THEN
        SELECT array_agg(n.resource_kind), array_agg(n.source_key) INTO kinds, keys
        FROM new_rows n JOIN old_rows o ON o.id = n.id
        WHERE n.status IS DISTINCT FROM o.status;
    ELSE
        SELECT array_agg(d.resource_kind), array_agg(d.source_key) INTO kinds, keys
        FROM new_rows n JOIN old_rows o ON o.document_id = n.document_id
        JOIN public.search_documents d ON d.id = n.document_id
        WHERE (n.title, n.document_data) IS DISTINCT FROM (o.title, o.document_data);
    END IF;
    IF kinds IS NULL THEN
        RETURN NULL;
    END IF;
    -- CASE keeps the casts away from keys of other kinds.
    PERFORM public.enqueue_record_search(
        ARRAY(
            SELECT DISTINCT c.record_id
            FROM unnest(kinds, keys) AS changed(kind, key)
            JOIN public.record_timeline_outcome_builds b
                ON b.build_id = CASE WHEN changed.kind = 'build' AND changed.key ~ '^[0-9]+$' THEN changed.key::bigint END
                AND NOT b.tied
            JOIN public.record_timeline_current c ON c.outcome_id = b.outcome_id
        )
    );
    PERFORM public.upsert_search_projection_requests(
        'record',
        ARRAY(
            SELECT d.source_key
            FROM unnest(kinds, keys) AS changed(kind, key)
            JOIN public.search_values v
                ON v.field_name = 'category_tag_id'
                AND v.numeric_value = CASE
                    WHEN changed.kind = 'metadata' AND changed.key ~ '^tag:[0-9]+$'
                    THEN split_part(changed.key, ':', 2)::numeric
                END
            JOIN public.search_documents d ON d.id = v.document_id AND d.resource_kind = 'record'
        ),
        'upsert'
    );
    RETURN NULL;
END;
$$;
""",
)
