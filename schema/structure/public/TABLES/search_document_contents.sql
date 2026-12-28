CREATE TABLE public.search_document_contents (
    document_id bigint NOT NULL,
    title text NOT NULL,
    subtitle text,
    description text,
    document_data jsonb DEFAULT '{}'::jsonb NOT NULL,
    source_hash text NOT NULL,
    embedding_text text DEFAULT ''::text NOT NULL,
    embedding_hash text NOT NULL,
    embedding public.vector(1536),
    embedding_model text,
    refreshed_at timestamp with time zone DEFAULT now() NOT NULL
);

COMMENT ON TABLE public.search_document_contents IS 'What a search result shows for its document, and the embedding of its text.';

COMMENT ON COLUMN public.search_document_contents.source_hash IS 'Digest of the whole document, to skip rewriting it unchanged.';

COMMENT ON COLUMN public.search_document_contents.embedding_hash IS 'Digest of embedding_text; the embedding is kept while it matches.';

ALTER TABLE ONLY public.search_document_contents
    ADD CONSTRAINT search_document_contents_pkey PRIMARY KEY (document_id);

CREATE INDEX search_document_contents_embedding_hnsw_idx ON public.search_document_contents USING hnsw (embedding public.vector_cosine_ops) WHERE (embedding IS NOT NULL);

CREATE TRIGGER search_document_contents_enqueue_dependents_update AFTER UPDATE ON public.search_document_contents REFERENCING OLD TABLE AS old_rows NEW TABLE AS new_rows FOR EACH STATEMENT EXECUTE FUNCTION public.enqueue_dependent_record_search();

ALTER TABLE ONLY public.search_document_contents
    ADD CONSTRAINT search_document_contents_document_id_fkey FOREIGN KEY (document_id) REFERENCES public.search_documents(id) ON DELETE CASCADE;

