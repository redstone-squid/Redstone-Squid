CREATE TABLE public.search_documents (
    id bigint NOT NULL,
    resource_kind text NOT NULL,
    source_key text NOT NULL,
    status text,
    normalized_title text NOT NULL,
    heading_terms text[] DEFAULT '{}'::text[] NOT NULL,
    search_vector tsvector NOT NULL,
    catalogue_order text
);
ALTER TABLE ONLY public.search_documents ALTER COLUMN search_vector SET STORAGE MAIN;
ALTER TABLE ONLY public.search_documents ALTER COLUMN search_vector SET COMPRESSION lz4;

COMMENT ON TABLE public.search_documents IS 'A searchable resource, holding only what matching, ranking and ordering read.

Common words match most of the catalogue, so a search can scan every row. What a result
shows is in SearchDocumentContent to keep these rows small. Every searchable fact is a
SearchValue row; `search_vector` and `heading_terms` are derived from those rows when
the document is written, for fast recall and ranking.';

COMMENT ON COLUMN public.search_documents.normalized_title IS 'Normalized title and subtitle, for title order and suggestions.';

COMMENT ON COLUMN public.search_documents.heading_terms IS 'Distinct sorted terms of the title and subtitle, to recognize a query that names the heading.';

COMMENT ON COLUMN public.search_documents.search_vector IS 'Stored in the row (STORAGE MAIN), because fetching it from TOAST made searches several times slower.';

COMMENT ON COLUMN public.search_documents.catalogue_order IS 'A record''s category catalogue order, so record listings can page through an index.';

ALTER TABLE ONLY public.search_documents
    ADD CONSTRAINT search_documents_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.search_documents
    ADD CONSTRAINT search_documents_resource_key UNIQUE (resource_kind, source_key);

CREATE INDEX search_documents_catalogue_order_idx ON public.search_documents USING btree (resource_kind, catalogue_order, normalized_title, id);

CREATE INDEX search_documents_scope_idx ON public.search_documents USING btree (resource_kind, status);

CREATE INDEX search_documents_search_vector_idx ON public.search_documents USING gin (search_vector);

CREATE TRIGGER search_documents_enqueue_dependents_delete AFTER DELETE ON public.search_documents REFERENCING OLD TABLE AS old_rows FOR EACH STATEMENT EXECUTE FUNCTION public.enqueue_dependent_record_search();

CREATE TRIGGER search_documents_enqueue_dependents_insert AFTER INSERT ON public.search_documents REFERENCING NEW TABLE AS new_rows FOR EACH STATEMENT EXECUTE FUNCTION public.enqueue_dependent_record_search();

CREATE TRIGGER search_documents_enqueue_dependents_update AFTER UPDATE ON public.search_documents REFERENCING OLD TABLE AS old_rows NEW TABLE AS new_rows FOR EACH STATEMENT EXECUTE FUNCTION public.enqueue_dependent_record_search();

