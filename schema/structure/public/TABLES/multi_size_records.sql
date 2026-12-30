CREATE TABLE public.multi_size_records (
    id bigint NOT NULL,
    query_id bigint NOT NULL,
    shape text NOT NULL,
    size integer,
    depth integer NOT NULL,
    title_parts jsonb NOT NULL,
    result jsonb NOT NULL,
    formulas jsonb NOT NULL,
    version_id smallint,
    changed_at timestamp with time zone NOT NULL,
    retired boolean NOT NULL,
    CONSTRAINT multi_size_records_depth_check CHECK ((depth >= 1)),
    CONSTRAINT multi_size_records_size_check CHECK ((((shape = ANY (ARRAY['height'::text, 'width'::text])) AND (size >= 1)) OR ((shape = ANY (ARRAY['square'::text, 'any'::text])) AND (size IS NULL))))
);

COMMENT ON TABLE public.multi_size_records IS 'A smallest-door record over many openings, such as every 3 high door, within a region query.

The row and its ID stay when the record retires, so links keep working and it can return.';

COMMENT ON COLUMN public.multi_size_records.result IS 'The last exact comparison, kept while later ones fail.';

COMMENT ON COLUMN public.multi_size_records.formulas IS 'The opening and volume formulas of each winning variant.';

COMMENT ON COLUMN public.multi_size_records.version_id IS 'The release the doors were compared at; null for all-time.';

ALTER TABLE ONLY public.multi_size_records
    ADD CONSTRAINT multi_size_records_identity_key UNIQUE NULLS NOT DISTINCT (query_id, shape, size, depth);

ALTER TABLE ONLY public.multi_size_records
    ADD CONSTRAINT multi_size_records_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.multi_size_records
    ADD CONSTRAINT multi_size_records_query_id_fkey FOREIGN KEY (query_id) REFERENCES public.door_region_queries(id) ON DELETE RESTRICT;

