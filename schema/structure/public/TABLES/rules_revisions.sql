CREATE TABLE public.rules_revisions (
    id bigint NOT NULL,
    rules_source_digest text NOT NULL,
    ranking_version text NOT NULL,
    title_format_version text NOT NULL,
    activated_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

COMMENT ON TABLE public.rules_revisions IS 'The rules source, ranking implementation and title format used for a catalogue publication.';

ALTER TABLE ONLY public.rules_revisions
    ADD CONSTRAINT rules_revisions_content_key UNIQUE (rules_source_digest, ranking_version, title_format_version);

ALTER TABLE ONLY public.rules_revisions
    ADD CONSTRAINT rules_revisions_pkey PRIMARY KEY (id);

