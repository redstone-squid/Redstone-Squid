CREATE TABLE public.door_region_snapshots (
    digest text NOT NULL,
    document jsonb NOT NULL
);

COMMENT ON TABLE public.door_region_snapshots IS 'Content-addressed arithmetic inputs shared by regional publications.';

ALTER TABLE ONLY public.door_region_snapshots
    ADD CONSTRAINT door_region_snapshots_pkey PRIMARY KEY (digest);

CREATE TRIGGER door_region_snapshots_immutable BEFORE DELETE OR UPDATE OR TRUNCATE ON public.door_region_snapshots FOR EACH STATEMENT EXECUTE FUNCTION public.reject_title_ledger_mutation();

