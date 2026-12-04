CREATE TABLE public.record_timeline_titles (
    id bigint NOT NULL,
    build_kind text NOT NULL,
    edition text NOT NULL,
    category_key text NOT NULL,
    base_title text NOT NULL,
    fingerprint bytea NOT NULL
);

COMMENT ON TABLE public.record_timeline_titles IS 'One criterion and category shared by an edition''s release timelines.';

COMMENT ON COLUMN public.record_timeline_titles.id IS 'Shared with one of the title''s records, preferably all-time, so record links keep working.';

ALTER TABLE ONLY public.record_timeline_titles
    ADD CONSTRAINT record_timeline_titles_identity UNIQUE (build_kind, edition, category_key, base_title);

ALTER TABLE ONLY public.record_timeline_titles
    ADD CONSTRAINT record_timeline_titles_pkey PRIMARY KEY (id);

