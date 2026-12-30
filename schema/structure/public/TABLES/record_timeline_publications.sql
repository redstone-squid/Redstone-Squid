CREATE TABLE public.record_timeline_publications (
    id bigint NOT NULL,
    record_id bigint NOT NULL,
    run_id bigint,
    published_at timestamp with time zone NOT NULL,
    gains_holder boolean DEFAULT false NOT NULL
);

COMMENT ON TABLE public.record_timeline_publications IS 'A snapshot of the releases and outcomes shown for a record.';

ALTER TABLE ONLY public.record_timeline_publications
    ADD CONSTRAINT record_timeline_publications_pkey PRIMARY KEY (id);

CREATE INDEX record_timeline_publications_gains_idx ON public.record_timeline_publications USING btree (published_at) WHERE gains_holder;

CREATE INDEX record_timeline_publications_record_time_idx ON public.record_timeline_publications USING btree (record_id, published_at, id);

CREATE TRIGGER record_timeline_publications_immutable BEFORE DELETE OR UPDATE OR TRUNCATE ON public.record_timeline_publications FOR EACH STATEMENT EXECUTE FUNCTION public.reject_title_ledger_mutation();

ALTER TABLE ONLY public.record_timeline_publications
    ADD CONSTRAINT record_timeline_publications_record_id_fkey FOREIGN KEY (record_id) REFERENCES public.records(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.record_timeline_publications
    ADD CONSTRAINT record_timeline_publications_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.record_computation_runs(id) ON DELETE RESTRICT;

