CREATE TABLE public.official_tag_syncs (
    revision text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    title_grammar integer
);

COMMENT ON TABLE public.official_tag_syncs IS 'A revision of the official tag definitions that a deploy applied, newest by `created_at`.';

COMMENT ON COLUMN public.official_tag_syncs.title_grammar IS 'The title rules it applied. Null for syncs from before this was kept.';

ALTER TABLE ONLY public.official_tag_syncs
    ADD CONSTRAINT official_tag_syncs_pkey PRIMARY KEY (revision);

