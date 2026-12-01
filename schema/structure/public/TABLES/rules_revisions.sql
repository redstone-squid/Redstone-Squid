CREATE TABLE public.rules_revisions (
    id bigint NOT NULL,
    rules_source_digest text NOT NULL,
    ranking_version text NOT NULL,
    title_format_version text NOT NULL,
    activated_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

COMMENT ON TABLE public.rules_revisions IS 'The rules source, ranking implementation and title format used for a catalogue publication.';

COMMENT ON COLUMN public.rules_revisions.rules_source_digest IS 'Pinned digest identifying the rules source adopted for this revision.';

COMMENT ON COLUMN public.rules_revisions.ranking_version IS 'Manually advanced when eligibility or ranking changes.';

COMMENT ON COLUMN public.rules_revisions.title_format_version IS 'Manually advanced when catalogue title generation changes.';

ALTER TABLE ONLY public.rules_revisions
    ADD CONSTRAINT rules_revisions_content_key UNIQUE (rules_source_digest, ranking_version, title_format_version);

ALTER TABLE ONLY public.rules_revisions
    ADD CONSTRAINT rules_revisions_pkey PRIMARY KEY (id);

