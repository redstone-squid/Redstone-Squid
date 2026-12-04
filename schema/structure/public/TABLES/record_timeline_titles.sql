CREATE TABLE public.record_timeline_titles (
    id bigint NOT NULL,
    build_kind text NOT NULL,
    edition text NOT NULL,
    category_key text NOT NULL,
    base_title text NOT NULL,
    fingerprint bytea NOT NULL,
    input_generation bigint
);

COMMENT ON TABLE public.record_timeline_titles IS 'One criterion and category shared by an edition''s release timelines.';

COMMENT ON COLUMN public.record_timeline_titles.id IS 'Titles that existed before the merge keep their all-time record''s ID.';

COMMENT ON COLUMN public.record_timeline_titles.fingerprint IS 'A digest of the title''s periods, empty while it has none.';

COMMENT ON COLUMN public.record_timeline_titles.input_generation IS 'The input generation that last published the title''s category; older batches leave it alone.';

ALTER TABLE ONLY public.record_timeline_titles
    ADD CONSTRAINT record_timeline_titles_identity UNIQUE (build_kind, edition, category_key, base_title);

ALTER TABLE ONLY public.record_timeline_titles
    ADD CONSTRAINT record_timeline_titles_pkey PRIMARY KEY (id);

