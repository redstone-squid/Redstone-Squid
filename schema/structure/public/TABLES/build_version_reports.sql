CREATE TABLE public.build_version_reports (
    id bigint NOT NULL,
    build_id bigint NOT NULL,
    version_id smallint NOT NULL,
    outcome text NOT NULL,
    reported_at timestamp with time zone DEFAULT now() NOT NULL,
    account_id bigint,
    server_key text,
    server_only boolean DEFAULT false NOT NULL,
    status text DEFAULT 'confirmed'::text NOT NULL,
    reviewer_id bigint,
    settlement_id uuid,
    settlement text,
    settled_at timestamp with time zone,
    CONSTRAINT build_version_reports_outcome_check CHECK ((outcome = ANY (ARRAY['attested'::text, 'incompatible'::text, 'submission_date'::text]))),
    CONSTRAINT build_version_reports_server_scope CHECK (((NOT server_only) OR (server_key IS NOT NULL))),
    CONSTRAINT build_version_reports_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'confirmed'::text, 'rejected'::text])))
);

COMMENT ON COLUMN public.build_version_reports.status IS 'Only confirmed reports decide which releases the build works in.';

COMMENT ON COLUMN public.build_version_reports.reviewer_id IS 'Who confirmed or rejected a member''s report.';

ALTER TABLE ONLY public.build_version_reports
    ADD CONSTRAINT build_version_reports_pkey PRIMARY KEY (id);

CREATE INDEX build_version_reports_build_version_idx ON public.build_version_reports USING btree (build_id, version_id, id DESC);

CREATE UNIQUE INDEX build_version_reports_pending_key ON public.build_version_reports USING btree (build_id, version_id, account_id) WHERE (status = 'pending'::text);

ALTER TABLE ONLY public.build_version_reports
    ADD CONSTRAINT build_version_reports_account_id_fkey FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.build_version_reports
    ADD CONSTRAINT build_version_reports_build_id_fkey FOREIGN KEY (build_id) REFERENCES public.builds(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.build_version_reports
    ADD CONSTRAINT build_version_reports_reviewer_id_fkey FOREIGN KEY (reviewer_id) REFERENCES public.accounts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.build_version_reports
    ADD CONSTRAINT build_version_reports_version_id_fkey FOREIGN KEY (version_id) REFERENCES public.versions(id) ON DELETE RESTRICT;

