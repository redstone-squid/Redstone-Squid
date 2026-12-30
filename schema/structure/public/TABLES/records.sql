CREATE TABLE public.records (
    id bigint NOT NULL,
    build_kind text NOT NULL,
    edition text NOT NULL,
    criterion text NOT NULL,
    fingerprint bytea NOT NULL,
    input_generation bigint,
    category_id bigint NOT NULL
);

COMMENT ON TABLE public.records IS 'One criterion and category shared by an edition''s release timelines.';

COMMENT ON COLUMN public.records.id IS 'Records that existed before releases were merged keep their all-time record''s ID.';

COMMENT ON COLUMN public.records.fingerprint IS 'A digest of the record''s periods, empty while it has none.';

COMMENT ON COLUMN public.records.input_generation IS 'The input generation that last published the record''s category; older batches leave it alone.';

ALTER TABLE ONLY public.records
    ADD CONSTRAINT records_identity UNIQUE (category_id, criterion);

ALTER TABLE ONLY public.records
    ADD CONSTRAINT records_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.records
    ADD CONSTRAINT records_category_id_fkey FOREIGN KEY (category_id) REFERENCES public.record_categories(id) ON DELETE RESTRICT;

