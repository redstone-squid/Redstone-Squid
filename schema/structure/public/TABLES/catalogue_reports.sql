CREATE TABLE public.catalogue_reports (
    id bigint NOT NULL,
    target character varying(10) NOT NULL,
    target_id bigint NOT NULL,
    reason character varying(2000) NOT NULL,
    reporter_id bigint,
    reviewer_id bigint,
    resolved boolean NOT NULL
);

COMMENT ON TABLE public.catalogue_reports IS 'A reported catalogue inaccuracy, retained after review.';

ALTER TABLE ONLY public.catalogue_reports ALTER COLUMN id SET DEFAULT nextval('public.catalogue_reports_id_seq'::regclass);

ALTER TABLE ONLY public.catalogue_reports
    ADD CONSTRAINT catalogue_reports_pkey PRIMARY KEY (id);

CREATE INDEX catalogue_reports_pending_idx ON public.catalogue_reports USING btree (resolved, id);

ALTER TABLE ONLY public.catalogue_reports
    ADD CONSTRAINT catalogue_reports_reporter_id_fkey FOREIGN KEY (reporter_id) REFERENCES public.accounts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.catalogue_reports
    ADD CONSTRAINT catalogue_reports_reviewer_id_fkey FOREIGN KEY (reviewer_id) REFERENCES public.accounts(id) ON DELETE SET NULL;

