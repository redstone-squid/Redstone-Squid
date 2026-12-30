CREATE TABLE public.record_timeline_periods (
    id bigint NOT NULL,
    record_id bigint NOT NULL,
    outcome_id bigint NOT NULL,
    held_during tstzrange NOT NULL,
    releases int4multirange,
    CONSTRAINT record_timeline_periods_bounds CHECK ((((releases IS NULL) OR (NOT isempty(releases))) AND (NOT isempty(held_during)) AND lower_inc(held_during) AND (NOT upper_inc(held_during))))
);

COMMENT ON TABLE public.record_timeline_periods IS 'An outcome during a holder period for a set of exact version IDs.';

ALTER TABLE ONLY public.record_timeline_periods
    ADD CONSTRAINT record_timeline_periods_all_time_no_overlap EXCLUDE USING gist (record_id WITH =, held_during WITH &&) WHERE ((releases IS NULL));

ALTER TABLE ONLY public.record_timeline_periods
    ADD CONSTRAINT record_timeline_periods_no_overlap EXCLUDE USING gist (record_id WITH =, releases WITH &&, held_during WITH &&);

ALTER TABLE ONLY public.record_timeline_periods
    ADD CONSTRAINT record_timeline_periods_pkey PRIMARY KEY (id);

CREATE INDEX record_timeline_periods_outcome_idx ON public.record_timeline_periods USING btree (outcome_id);

ALTER TABLE ONLY public.record_timeline_periods
    ADD CONSTRAINT record_timeline_periods_outcome_id_fkey FOREIGN KEY (outcome_id) REFERENCES public.record_timeline_outcomes(id);

ALTER TABLE ONLY public.record_timeline_periods
    ADD CONSTRAINT record_timeline_periods_record_id_fkey FOREIGN KEY (record_id) REFERENCES public.records(id) ON DELETE CASCADE;

