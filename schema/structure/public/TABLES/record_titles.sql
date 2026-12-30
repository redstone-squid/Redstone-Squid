CREATE TABLE public.record_titles (
    id bigint NOT NULL,
    rules_revision_id bigint NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    title text NOT NULL,
    subtitle text,
    title_diagnostics jsonb DEFAULT '[]'::jsonb NOT NULL,
    record_id bigint NOT NULL,
    inline_name text NOT NULL,
    title_parts jsonb,
    requested boolean DEFAULT false NOT NULL
);

COMMENT ON TABLE public.record_titles IS 'The wording of one record under a rules revision.';

COMMENT ON COLUMN public.record_titles.requested IS 'Whether someone looked the category up, so rebuilds keep ranking it.';

ALTER TABLE ONLY public.record_titles
    ADD CONSTRAINT record_titles_identity_key UNIQUE (rules_revision_id, record_id);

ALTER TABLE ONLY public.record_titles
    ADD CONSTRAINT record_titles_pkey PRIMARY KEY (id);

CREATE INDEX record_titles_latest_idx ON public.record_titles USING btree (record_id, id);

ALTER TABLE ONLY public.record_titles
    ADD CONSTRAINT record_titles_record_id_fkey FOREIGN KEY (record_id) REFERENCES public.records(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.record_titles
    ADD CONSTRAINT record_titles_rules_revision_id_fkey FOREIGN KEY (rules_revision_id) REFERENCES public.rules_revisions(id) ON DELETE RESTRICT;

