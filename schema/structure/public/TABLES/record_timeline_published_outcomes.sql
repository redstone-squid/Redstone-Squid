CREATE TABLE public.record_timeline_published_outcomes (
    id bigint NOT NULL,
    publication_id bigint NOT NULL,
    outcome_id bigint NOT NULL,
    releases int4multirange,
    CONSTRAINT record_timeline_published_outcomes_releases CHECK ((NOT isempty(releases)))
);

COMMENT ON TABLE public.record_timeline_published_outcomes IS 'One outcome shared by the releases inside an archived publication.';

ALTER TABLE ONLY public.record_timeline_published_outcomes
    ADD CONSTRAINT record_timeline_published_outcomes_pkey PRIMARY KEY (id);

CREATE INDEX ix_record_timeline_published_outcomes_publication_id ON public.record_timeline_published_outcomes USING btree (publication_id);

CREATE INDEX record_timeline_published_outcomes_outcome_idx ON public.record_timeline_published_outcomes USING btree (outcome_id);

CREATE TRIGGER record_timeline_published_outcomes_immutable BEFORE DELETE OR UPDATE OR TRUNCATE ON public.record_timeline_published_outcomes FOR EACH STATEMENT EXECUTE FUNCTION public.reject_title_ledger_mutation();

ALTER TABLE ONLY public.record_timeline_published_outcomes
    ADD CONSTRAINT record_timeline_published_outcomes_outcome_id_fkey FOREIGN KEY (outcome_id) REFERENCES public.record_timeline_outcomes(id);

ALTER TABLE ONLY public.record_timeline_published_outcomes
    ADD CONSTRAINT record_timeline_published_outcomes_publication_id_fkey FOREIGN KEY (publication_id) REFERENCES public.record_timeline_publications(id) ON DELETE RESTRICT;

