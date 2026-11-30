CREATE TABLE public.title_ledger (
    id bigint NOT NULL,
    title_id bigint NOT NULL,
    run_id bigint NOT NULL,
    definition_id bigint NOT NULL,
    published_at timestamp with time zone NOT NULL,
    retired boolean NOT NULL,
    holders jsonb NOT NULL,
    frontier jsonb,
    CONSTRAINT title_ledger_retired_holders_check CHECK (((NOT retired) OR (holders = '[]'::jsonb)))
);

COMMENT ON TABLE public.title_ledger IS 'What Squid published for a record from `published_at` until the record''s next entry.

Unlike RecordHolderHistory, entries are never rewritten: they keep the
holders and measurements as published, even after later edits or rules
changes would compute something else. A publication appends an entry when a
record appears, retires, or revives, or when its holders or their
measurements change. Records published before the ledger existed start with
their result at that time; retired ones start at their next revival.';

COMMENT ON COLUMN public.title_ledger.definition_id IS 'The rules revision the entry was published under; a retirement keeps the last one.';

COMMENT ON COLUMN public.title_ledger.holders IS 'Holders as objects with build_id and metric_snapshot.';

ALTER TABLE ONLY public.title_ledger
    ADD CONSTRAINT title_ledger_pkey PRIMARY KEY (id);

CREATE INDEX title_ledger_definition_idx ON public.title_ledger USING btree (definition_id);

CREATE INDEX title_ledger_run_idx ON public.title_ledger USING btree (run_id);

CREATE INDEX title_ledger_title_published_idx ON public.title_ledger USING btree (title_id, published_at);

CREATE TRIGGER title_ledger_immutable BEFORE DELETE OR UPDATE OR TRUNCATE ON public.title_ledger FOR EACH STATEMENT EXECUTE FUNCTION public.reject_title_ledger_mutation();

ALTER TABLE ONLY public.title_ledger
    ADD CONSTRAINT title_ledger_definition_id_fkey FOREIGN KEY (definition_id) REFERENCES public.title_definitions(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.title_ledger
    ADD CONSTRAINT title_ledger_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.record_computation_runs(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.title_ledger
    ADD CONSTRAINT title_ledger_title_id_fkey FOREIGN KEY (title_id) REFERENCES public.record_titles(id) ON DELETE RESTRICT;

