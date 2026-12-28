"""Move what search results show out of search_documents.

Revision ID: c41f7a9be260
Revises: a6e1c93d5b20
Create Date: 2026-12-28 12:00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "c41f7a9be260"
down_revision: str | Sequence[str] | None = "a6e1c93d5b20"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# Set to True only if the previous release can still read and write this schema.
compatible_with_parent = False

_CONTENT = (
    "title, subtitle, description, document_data, source_hash, embedding_text, embedding_hash,"
    " embedding, embedding_model, refreshed_at"
)

_ENQUEUE_DEPENDENTS = """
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
    PERFORM public.enqueue_title_search(
        ARRAY(
            SELECT DISTINCT c.title_id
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
"""

_ENQUEUE_DEPENDENTS_BEFORE = """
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
    ELSE
        SELECT array_agg(n.resource_kind), array_agg(n.source_key) INTO kinds, keys
        FROM new_rows n JOIN old_rows o ON o.id = n.id
        WHERE (n.title, n.status, n.document_data) IS DISTINCT FROM (o.title, o.status, o.document_data);
    END IF;
    IF kinds IS NULL THEN
        RETURN NULL;
    END IF;
    -- CASE keeps the casts away from keys of other kinds.
    PERFORM public.enqueue_title_search(
        ARRAY(
            SELECT DISTINCT c.title_id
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
"""


def upgrade() -> None:
    """Copy the display columns to their own table, then rewrite search_documents without them.

    The rewrite locks search_documents and rebuilds its indexes, so stop the services first.
    """
    op.execute("SET LOCAL maintenance_work_mem = '512MB'")
    # Parallel index builds take that memory from /dev/shm, which is only 256 MB in the database container.
    op.execute("SET LOCAL max_parallel_maintenance_workers = 0")
    op.execute("LOCK TABLE search_documents IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        CREATE TABLE search_document_contents (
            document_id bigint NOT NULL,
            title text NOT NULL,
            subtitle text,
            description text,
            document_data jsonb DEFAULT '{}'::jsonb NOT NULL,
            source_hash text NOT NULL,
            embedding_text text DEFAULT ''::text NOT NULL,
            embedding_hash text NOT NULL,
            embedding vector(1536),
            embedding_model text,
            refreshed_at timestamp with time zone DEFAULT now() NOT NULL
        )
    """)
    op.execute("ALTER TABLE search_document_contents ALTER embedding SET STORAGE EXTERNAL")
    op.execute(
        f"INSERT INTO search_document_contents (document_id, {_CONTENT}) SELECT id, {_CONTENT} FROM search_documents"
    )
    # ALTER TYPE rewrites every row, which drops the moved columns' space and recompresses the
    # vectors. STORAGE MAIN keeps them in the row, where a scan does not fetch each from TOAST.
    op.execute("""
        ALTER TABLE search_documents
            DROP COLUMN title,
            DROP COLUMN subtitle,
            DROP COLUMN description,
            DROP COLUMN document_data,
            DROP COLUMN source_hash,
            DROP COLUMN embedding_text,
            DROP COLUMN embedding_hash,
            DROP COLUMN embedding,
            DROP COLUMN embedding_model,
            DROP COLUMN refreshed_at,
            ALTER COLUMN search_vector TYPE tsvector USING search_vector::text::tsvector,
            ALTER COLUMN search_vector SET STORAGE MAIN,
            ALTER COLUMN search_vector SET COMPRESSION lz4
    """)
    op.execute("""
        ALTER TABLE search_document_contents
            ADD CONSTRAINT search_document_contents_pkey PRIMARY KEY (document_id),
            ADD CONSTRAINT search_document_contents_document_id_fkey
                FOREIGN KEY (document_id) REFERENCES search_documents(id) ON DELETE CASCADE
    """)
    op.execute("""
        CREATE INDEX search_document_contents_embedding_hnsw_idx ON search_document_contents
            USING hnsw (embedding vector_cosine_ops) WHERE embedding IS NOT NULL
    """)
    op.execute(_ENQUEUE_DEPENDENTS)
    op.execute("""
        CREATE TRIGGER search_document_contents_enqueue_dependents_update
            AFTER UPDATE ON public.search_document_contents
            REFERENCING OLD TABLE AS old_rows NEW TABLE AS new_rows
            FOR EACH STATEMENT
            EXECUTE FUNCTION public.enqueue_dependent_record_search()
    """)
    op.execute("""
        COMMENT ON TABLE search_documents IS 'A searchable resource, holding only what matching, ranking and ordering read.

Common words match most of the catalogue, so a search can scan every row. What a result
shows is in SearchDocumentContent to keep these rows small. Every searchable fact is a
SearchValue row; `search_vector` and `heading_terms` are derived from those rows when
the document is written, for fast recall and ranking.'
    """)
    op.execute(
        "COMMENT ON COLUMN search_documents.search_vector IS 'Stored in the row (STORAGE MAIN), because fetching it from TOAST made searches several times slower.'"
    )
    op.execute(
        "COMMENT ON TABLE search_document_contents IS 'What a search result shows for its document, and the embedding of its text.'"
    )
    op.execute(
        "COMMENT ON COLUMN search_document_contents.source_hash IS 'Digest of the whole document, to skip rewriting it unchanged.'"
    )
    op.execute(
        "COMMENT ON COLUMN search_document_contents.embedding_hash IS 'Digest of embedding_text; the embedding is kept while it matches.'"
    )
    op.execute("ANALYZE search_documents, search_document_contents")


def downgrade() -> None:
    op.execute("DROP TRIGGER search_document_contents_enqueue_dependents_update ON search_document_contents")
    op.execute("ALTER TABLE search_documents DISABLE TRIGGER USER")
    op.execute("""
        ALTER TABLE search_documents
            ADD COLUMN title text,
            ADD COLUMN subtitle text,
            ADD COLUMN description text,
            ADD COLUMN document_data jsonb DEFAULT '{}'::jsonb NOT NULL,
            ADD COLUMN source_hash text,
            ADD COLUMN embedding_text text DEFAULT ''::text NOT NULL,
            ADD COLUMN embedding_hash text,
            ADD COLUMN embedding vector(1536),
            ADD COLUMN embedding_model text,
            ADD COLUMN refreshed_at timestamp with time zone DEFAULT now() NOT NULL,
            ALTER COLUMN search_vector SET STORAGE EXTENDED,
            ALTER COLUMN search_vector SET COMPRESSION DEFAULT
    """)
    op.execute(f"""
        UPDATE search_documents SET ({_CONTENT}) = (
            SELECT {_CONTENT} FROM search_document_contents WHERE document_id = search_documents.id
        )
    """)
    op.execute("ALTER TABLE search_documents ENABLE TRIGGER USER")
    op.execute("""
        ALTER TABLE search_documents
            ALTER COLUMN title SET NOT NULL,
            ALTER COLUMN source_hash SET NOT NULL,
            ALTER COLUMN embedding_hash SET NOT NULL
    """)
    op.execute("""
        CREATE INDEX search_documents_embedding_hnsw_idx ON search_documents
            USING hnsw (embedding vector_cosine_ops) WHERE embedding IS NOT NULL
    """)
    op.execute(_ENQUEUE_DEPENDENTS_BEFORE)
    op.execute("DROP TABLE search_document_contents")
