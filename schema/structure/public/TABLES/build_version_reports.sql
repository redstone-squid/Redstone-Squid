CREATE TABLE public.build_version_reports (
    id bigint NOT NULL,
    build_id bigint NOT NULL,
    version_id smallint NOT NULL,
    outcome text NOT NULL,
    reported_at timestamp with time zone DEFAULT now() NOT NULL,
    account_id bigint,
    server_key text,
    server_only boolean DEFAULT false NOT NULL,
    CONSTRAINT build_version_reports_outcome_check CHECK ((outcome = ANY (ARRAY['attested'::text, 'incompatible'::text, 'submission_date'::text]))),
    CONSTRAINT build_version_reports_server_scope CHECK (((NOT server_only) OR (server_key IS NOT NULL)))
);

ALTER TABLE ONLY public.build_version_reports
    ADD CONSTRAINT build_version_reports_pkey PRIMARY KEY (id);

CREATE INDEX build_version_reports_build_version_idx ON public.build_version_reports USING btree (build_id, version_id, id DESC);

ALTER TABLE ONLY public.build_version_reports
    ADD CONSTRAINT build_version_reports_account_id_fkey FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.build_version_reports
    ADD CONSTRAINT build_version_reports_build_id_fkey FOREIGN KEY (build_id) REFERENCES public.builds(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.build_version_reports
    ADD CONSTRAINT build_version_reports_version_id_fkey FOREIGN KEY (version_id) REFERENCES public.versions(id) ON DELETE RESTRICT;

