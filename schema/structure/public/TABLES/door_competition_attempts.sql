CREATE TABLE public.door_competition_attempts (
    competition_id bigint NOT NULL,
    run_id bigint NOT NULL,
    checked_at timestamp with time zone NOT NULL,
    captured_at timestamp with time zone,
    version_id smallint,
    snapshot_digest text,
    result jsonb,
    published boolean NOT NULL,
    retired boolean NOT NULL,
    CONSTRAINT door_competition_attempts_outcome_check CHECK (((retired AND (result IS NULL) AND (snapshot_digest IS NULL) AND published) OR ((NOT retired) AND (result IS NOT NULL) AND (snapshot_digest IS NOT NULL)))),
    CONSTRAINT door_competition_attempts_published_check CHECK (((NOT published) OR retired OR (((result ->> 'status'::text) = 'exact'::text) IS TRUE)))
);

COMMENT ON TABLE public.door_competition_attempts IS 'Immutable regional result or failure for one competition in a computation run.';

ALTER TABLE ONLY public.door_competition_attempts
    ADD CONSTRAINT door_competition_attempts_pkey PRIMARY KEY (competition_id, run_id);

CREATE TRIGGER door_competition_attempts_immutable BEFORE DELETE OR UPDATE OR TRUNCATE ON public.door_competition_attempts FOR EACH STATEMENT EXECUTE FUNCTION public.reject_title_ledger_mutation();

ALTER TABLE ONLY public.door_competition_attempts
    ADD CONSTRAINT door_competition_attempts_competition_id_fkey FOREIGN KEY (competition_id) REFERENCES public.door_record_competitions(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.door_competition_attempts
    ADD CONSTRAINT door_competition_attempts_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.record_computation_runs(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.door_competition_attempts
    ADD CONSTRAINT door_competition_attempts_snapshot_digest_fkey FOREIGN KEY (snapshot_digest) REFERENCES public.door_competition_snapshots(digest) ON DELETE RESTRICT;

