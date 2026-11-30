CREATE TABLE public.door_record_competitions (
    id bigint NOT NULL,
    identity_key text NOT NULL,
    identity_document jsonb NOT NULL,
    retired boolean NOT NULL,
    checked_at timestamp with time zone NOT NULL,
    latest_run_id bigint NOT NULL,
    published_run_id bigint,
    latest_fingerprint text,
    published_fingerprint text
);

COMMENT ON TABLE public.door_record_competitions IS 'The latest check and publication for one size-independent door competition.';

ALTER TABLE ONLY public.door_record_competitions
    ADD CONSTRAINT door_record_competitions_identity_key_key UNIQUE (identity_key);

ALTER TABLE ONLY public.door_record_competitions
    ADD CONSTRAINT door_record_competitions_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.door_record_competitions
    ADD CONSTRAINT door_record_competitions_latest_run_id_fkey FOREIGN KEY (latest_run_id) REFERENCES public.record_computation_runs(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.door_record_competitions
    ADD CONSTRAINT door_record_competitions_published_run_id_fkey FOREIGN KEY (published_run_id) REFERENCES public.record_computation_runs(id) ON DELETE RESTRICT;

