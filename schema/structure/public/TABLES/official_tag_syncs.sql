CREATE TABLE public.official_tag_syncs (
    revision text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

COMMENT ON TABLE public.official_tag_syncs IS 'A revision of the official tag definitions that a deploy applied, newest by `created_at`.';

ALTER TABLE ONLY public.official_tag_syncs
    ADD CONSTRAINT official_tag_syncs_pkey PRIMARY KEY (revision);

