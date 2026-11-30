CREATE TABLE public.door_competition_snapshots (
    digest text NOT NULL,
    document jsonb NOT NULL
);

COMMENT ON TABLE public.door_competition_snapshots IS 'Content-addressed arithmetic inputs shared by competition publications.';

ALTER TABLE ONLY public.door_competition_snapshots
    ADD CONSTRAINT door_competition_snapshots_pkey PRIMARY KEY (digest);

CREATE TRIGGER door_competition_snapshots_immutable BEFORE DELETE OR UPDATE OR TRUNCATE ON public.door_competition_snapshots FOR EACH STATEMENT EXECUTE FUNCTION public.reject_title_ledger_mutation();

