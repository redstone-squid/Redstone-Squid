CREATE TABLE public.door_region_queries (
    id bigint NOT NULL,
    identity_key text NOT NULL,
    identity_document jsonb NOT NULL,
    retired boolean,
    checked_at timestamp with time zone,
    latest_run_id bigint,
    published_run_id bigint,
    latest_fingerprint text,
    published_fingerprint text
);

COMMENT ON TABLE public.door_region_queries IS 'A door category that has had a multi-size record.';

ALTER TABLE ONLY public.door_region_queries
    ADD CONSTRAINT door_region_queries_identity_key_key UNIQUE (identity_key);

ALTER TABLE ONLY public.door_region_queries
    ADD CONSTRAINT door_region_queries_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.door_region_queries
    ADD CONSTRAINT door_region_queries_latest_run_id_fkey FOREIGN KEY (latest_run_id) REFERENCES public.record_computation_runs(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.door_region_queries
    ADD CONSTRAINT door_region_queries_published_run_id_fkey FOREIGN KEY (published_run_id) REFERENCES public.record_computation_runs(id) ON DELETE RESTRICT;

