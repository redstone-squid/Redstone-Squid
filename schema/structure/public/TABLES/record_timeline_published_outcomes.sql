CREATE TABLE public.record_timeline_published_outcomes (
    id bigint NOT NULL,
    publication_id bigint NOT NULL,
    outcome_id bigint NOT NULL,
    releases int4multirange NOT NULL,
    CONSTRAINT record_timeline_published_outcomes_releases CHECK ((NOT isempty(releases)))
);

ALTER TABLE ONLY public.record_timeline_published_outcomes
    ADD CONSTRAINT record_timeline_published_outcomes_pkey PRIMARY KEY (id);

CREATE INDEX ix_record_timeline_published_outcomes_publication_id ON public.record_timeline_published_outcomes USING btree (publication_id);

CREATE INDEX record_timeline_published_outcomes_outcome_idx ON public.record_timeline_published_outcomes USING btree (outcome_id);

CREATE TRIGGER reject_mutation BEFORE DELETE OR UPDATE OR TRUNCATE ON public.record_timeline_published_outcomes FOR EACH STATEMENT EXECUTE FUNCTION public.reject_title_ledger_mutation();

ALTER TABLE ONLY public.record_timeline_published_outcomes
    ADD CONSTRAINT record_timeline_published_outcomes_outcome_id_fkey FOREIGN KEY (outcome_id) REFERENCES public.record_timeline_outcomes(id);

ALTER TABLE ONLY public.record_timeline_published_outcomes
    ADD CONSTRAINT record_timeline_published_outcomes_publication_id_fkey FOREIGN KEY (publication_id) REFERENCES public.record_timeline_publications(id) ON DELETE RESTRICT;

