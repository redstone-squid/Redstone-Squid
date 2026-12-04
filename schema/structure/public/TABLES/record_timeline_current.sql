CREATE TABLE public.record_timeline_current (
    id bigint NOT NULL,
    title_id bigint NOT NULL,
    outcome_id bigint NOT NULL,
    releases int4multirange,
    CONSTRAINT record_timeline_current_releases CHECK ((NOT isempty(releases)))
);

COMMENT ON TABLE public.record_timeline_current IS 'Current outcomes include builds whose completion date is unknown.';

ALTER TABLE ONLY public.record_timeline_current
    ADD CONSTRAINT record_timeline_current_no_overlap EXCLUDE USING gist (title_id WITH =, releases WITH &&);

ALTER TABLE ONLY public.record_timeline_current
    ADD CONSTRAINT record_timeline_current_pkey PRIMARY KEY (id);

CREATE UNIQUE INDEX record_timeline_current_all_time_key ON public.record_timeline_current USING btree (title_id) WHERE (releases IS NULL);

CREATE INDEX record_timeline_current_outcome_idx ON public.record_timeline_current USING btree (outcome_id);

ALTER TABLE ONLY public.record_timeline_current
    ADD CONSTRAINT record_timeline_current_outcome_id_fkey FOREIGN KEY (outcome_id) REFERENCES public.record_timeline_outcomes(id);

ALTER TABLE ONLY public.record_timeline_current
    ADD CONSTRAINT record_timeline_current_title_id_fkey FOREIGN KEY (title_id) REFERENCES public.record_timeline_titles(id) ON DELETE CASCADE;

