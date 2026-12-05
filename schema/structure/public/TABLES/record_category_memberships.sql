CREATE TABLE public.record_category_memberships (
    id bigint NOT NULL,
    build_kind text NOT NULL,
    version_id smallint,
    build_ids bigint[] NOT NULL,
    category_id bigint NOT NULL
);

COMMENT ON TABLE public.record_category_memberships IS 'Build IDs at the last publication of a scoped category, including deleted builds awaiting recomputation.';

ALTER TABLE ONLY public.record_category_memberships
    ADD CONSTRAINT record_category_memberships_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.record_category_memberships
    ADD CONSTRAINT record_category_memberships_scope_key UNIQUE NULLS NOT DISTINCT (version_id, category_id);

CREATE INDEX record_category_memberships_builds_idx ON public.record_category_memberships USING gin (build_ids);

ALTER TABLE ONLY public.record_category_memberships
    ADD CONSTRAINT record_category_memberships_category_id_fkey FOREIGN KEY (category_id) REFERENCES public.record_categories(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.record_category_memberships
    ADD CONSTRAINT record_category_memberships_version_id_fkey FOREIGN KEY (version_id) REFERENCES public.versions(id);

