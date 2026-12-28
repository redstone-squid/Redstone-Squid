"""Keep one search document for a record that the same builds hold at all-time and at a release.

Revision ID: d94e0b7c3a15
Revises: e27d5b90c4f8
Create Date: 2026-12-28 17:00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "d94e0b7c3a15"
down_revision: str | Sequence[str] | None = "e27d5b90c4f8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# Set to True only if the previous release can still read and write this schema.
compatible_with_parent = False

_ENQUEUE_ALIAS = """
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
            JOIN public.record_timeline_titles t ON t.edition = target.edition
            WHERE target.version_id IS NOT NULL
            UNION
            SELECT 'record:' || t.id::text
            FROM public.record_timeline_titles t
            WHERE t.edition = ANY(editions)
        ),
        'upsert'
    );
    RETURN NULL;
END;
$$;
"""

_PREVIOUS_ENQUEUE_ALIAS = """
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
            JOIN public.record_timeline_titles t ON t.edition = target.edition
            WHERE target.version_id IS NOT NULL
        ),
        'upsert'
    );
    RETURN NULL;
END;
$$;
"""


def upgrade() -> None:
    op.execute(_ENQUEUE_ALIAS)
    op.execute("SET LOCAL maintenance_work_mem = '512MB'")
    # Parallel index builds take that memory from /dev/shm, which is only 256 MB in the database container.
    op.execute("SET LOCAL max_parallel_maintenance_workers = 0")
    op.execute("""
        CREATE TEMPORARY TABLE merged_documents ON COMMIT DROP AS
        SELECT copy.id AS copy_id, kept.id AS kept_id
        FROM search_documents copy
        JOIN record_timeline_current scoped
            ON scoped.title_id = substring(copy.source_key FROM '^record:([0-9]+)@')::bigint
            AND scoped.releases @> split_part(copy.source_key, '@', 2)::integer
        JOIN record_timeline_current all_time
            ON all_time.title_id = scoped.title_id AND all_time.releases IS NULL
            AND (all_time.outcome_id = scoped.outcome_id OR
                ARRAY(SELECT build_id FROM record_timeline_outcome_builds
                      WHERE outcome_id = all_time.outcome_id AND NOT tied ORDER BY build_id)
                = ARRAY(SELECT build_id FROM record_timeline_outcome_builds
                        WHERE outcome_id = scoped.outcome_id AND NOT tied ORDER BY build_id))
        JOIN search_documents kept
            ON kept.resource_kind = 'record' AND kept.source_key = 'record:' || scoped.title_id AND kept.status = 'current'
        WHERE copy.resource_kind = 'record' AND copy.source_key LIKE '%@%' AND copy.status = 'current'
    """)
    op.execute("CREATE UNIQUE INDEX ON merged_documents (copy_id)")
    op.execute("ANALYZE merged_documents")
    # The kept document takes over the release the copy answered for.
    op.execute("""
        INSERT INTO search_values
            (document_id, field_name, ordinal, text_value, normalized_text, term_vector, unit_sequence, locale)
        SELECT m.kept_id, v.field_name,
            (SELECT max(o.ordinal) FROM search_values o WHERE o.document_id = m.kept_id AND o.field_name = v.field_name)
                + row_number() OVER (PARTITION BY m.kept_id ORDER BY v.normalized_text),
            v.text_value, v.normalized_text, v.term_vector, v.unit_sequence, v.locale
        FROM merged_documents m
        JOIN search_values v ON v.document_id = m.copy_id AND v.field_name = 'record_version'
    """)
    # Nothing that other documents show has changed, so queue no dependents.
    op.execute("ALTER TABLE search_documents DISABLE TRIGGER search_documents_enqueue_dependents_delete")
    op.execute("DELETE FROM search_documents WHERE id IN (SELECT copy_id FROM merged_documents)")
    op.execute("ALTER TABLE search_documents ENABLE TRIGGER search_documents_enqueue_dependents_delete")
    # Every search scans this table, so rewrite it without the space the copies took. CLUSTER would keep
    # the rows deleted in this transaction.
    op.execute(
        "ALTER TABLE search_documents ALTER COLUMN normalized_title SET DATA TYPE text USING normalized_title || ''"
    )
    op.execute("ANALYZE search_documents, search_values")


def downgrade() -> None:
    op.execute(_PREVIOUS_ENQUEUE_ALIAS)
    # The previous release expects a document per release, which its worker rebuilds.
    op.execute("""
        SELECT enqueue_title_search(ARRAY(SELECT id FROM record_timeline_titles))
    """)
