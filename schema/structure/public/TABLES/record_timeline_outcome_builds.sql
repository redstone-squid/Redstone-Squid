CREATE TABLE public.record_timeline_outcome_builds (
    outcome_id bigint NOT NULL,
    build_id bigint NOT NULL,
    tied boolean NOT NULL
);

COMMENT ON TABLE public.record_timeline_outcome_builds IS 'A build that holds or ties an outcome, so a build''s standings can be found.';

COMMENT ON COLUMN public.record_timeline_outcome_builds.tied IS 'Whether the build ties the holders rather than holding.';

ALTER TABLE ONLY public.record_timeline_outcome_builds
    ADD CONSTRAINT record_timeline_outcome_builds_pkey PRIMARY KEY (outcome_id, build_id);

CREATE INDEX record_timeline_outcome_builds_build_idx ON public.record_timeline_outcome_builds USING btree (build_id);

ALTER TABLE ONLY public.record_timeline_outcome_builds
    ADD CONSTRAINT record_timeline_outcome_builds_outcome_id_fkey FOREIGN KEY (outcome_id) REFERENCES public.record_timeline_outcomes(id) ON DELETE CASCADE;

