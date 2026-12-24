CREATE TABLE public.catalogue_reports (
    id bigint NOT NULL,
    build_id bigint,
    note character varying(2000),
    reporter_id bigint,
    reviewer_id bigint,
    kind text NOT NULL,
    category text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    status text DEFAULT 'open'::text NOT NULL,
    resolved_at timestamp with time zone,
    record_id bigint,
    cleanup_revision bigint,
    resolution_id uuid,
    CONSTRAINT catalogue_reports_category_check CHECK (((kind = 'wrong_category'::text) = (category IS NOT NULL))),
    CONSTRAINT catalogue_reports_cleanup_revision_check CHECK (((cleanup_revision IS NULL) OR ((cleanup_revision > 0) AND (kind = 'incorrect_data'::text) AND (reporter_id IS NULL)))),
    CONSTRAINT catalogue_reports_kind_check CHECK ((kind = ANY (ARRAY['incorrect_data'::text, 'invalid'::text, 'wrong_category'::text, 'better_build'::text]))),
    CONSTRAINT catalogue_reports_resolved_check CHECK (((status = 'open'::text) = (resolved_at IS NULL))),
    CONSTRAINT catalogue_reports_status_check CHECK ((status = ANY (ARRAY['open'::text, 'actioned'::text, 'dismissed'::text]))),
    CONSTRAINT catalogue_reports_subject_check CHECK ((((kind = 'better_build'::text) = (record_id IS NOT NULL)) AND ((build_id IS NULL) = (record_id IS NOT NULL))))
);

COMMENT ON TABLE public.catalogue_reports IS 'A visitor''s report that a published build is wrong or that another build should hold a record, retained after review.';

COMMENT ON COLUMN public.catalogue_reports.category IS 'The category the reporter thinks the build belongs in.';

COMMENT ON COLUMN public.catalogue_reports.cleanup_revision IS 'The build revision inspected by the description cleanup, if it filed this report.';

ALTER TABLE ONLY public.catalogue_reports ALTER COLUMN id SET DEFAULT nextval('public.catalogue_reports_id_seq'::regclass);

ALTER TABLE ONLY public.catalogue_reports
    ADD CONSTRAINT catalogue_reports_pkey PRIMARY KEY (id);

CREATE UNIQUE INDEX catalogue_reports_cleanup_revision_key ON public.catalogue_reports USING btree (build_id, cleanup_revision) WHERE (cleanup_revision IS NOT NULL);

CREATE INDEX catalogue_reports_open_idx ON public.catalogue_reports USING btree (build_id, kind, id) WHERE (status = 'open'::text);

CREATE UNIQUE INDEX catalogue_reports_open_record_reporter_key ON public.catalogue_reports USING btree (record_id, reporter_id) WHERE ((status = 'open'::text) AND (record_id IS NOT NULL));

CREATE UNIQUE INDEX catalogue_reports_open_reporter_key ON public.catalogue_reports USING btree (build_id, kind, reporter_id) WHERE (status = 'open'::text);

ALTER TABLE ONLY public.catalogue_reports
    ADD CONSTRAINT catalogue_reports_build_id_fkey FOREIGN KEY (build_id) REFERENCES public.builds(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.catalogue_reports
    ADD CONSTRAINT catalogue_reports_record_id_fkey FOREIGN KEY (record_id) REFERENCES public.record_timeline_titles(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.catalogue_reports
    ADD CONSTRAINT catalogue_reports_reporter_id_fkey FOREIGN KEY (reporter_id) REFERENCES public.accounts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.catalogue_reports
    ADD CONSTRAINT catalogue_reports_reviewer_id_fkey FOREIGN KEY (reviewer_id) REFERENCES public.accounts(id) ON DELETE SET NULL;

