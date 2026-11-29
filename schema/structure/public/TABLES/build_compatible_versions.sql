CREATE TABLE public.build_compatible_versions (
    build_id bigint NOT NULL,
    version_id smallint NOT NULL,
    basis_version_id smallint NOT NULL,
    report_id bigint,
    origin text NOT NULL
);

ALTER TABLE ONLY public.build_compatible_versions
    ADD CONSTRAINT build_compatible_versions_pkey PRIMARY KEY (build_id, version_id);

CREATE INDEX build_compatible_versions_version_idx ON public.build_compatible_versions USING btree (version_id);

CREATE TRIGGER build_compatible_versions_enqueue_build_change AFTER INSERT OR DELETE OR UPDATE ON public.build_compatible_versions FOR EACH ROW EXECUTE FUNCTION public.enqueue_build_change();

ALTER TABLE ONLY public.build_compatible_versions
    ADD CONSTRAINT build_compatible_versions_basis_version_id_fkey FOREIGN KEY (basis_version_id) REFERENCES public.versions(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.build_compatible_versions
    ADD CONSTRAINT build_compatible_versions_build_id_fkey FOREIGN KEY (build_id) REFERENCES public.builds(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.build_compatible_versions
    ADD CONSTRAINT build_compatible_versions_report_id_fkey FOREIGN KEY (report_id) REFERENCES public.build_version_reports(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.build_compatible_versions
    ADD CONSTRAINT build_compatible_versions_version_id_fkey FOREIGN KEY (version_id) REFERENCES public.versions(id) ON DELETE CASCADE;

