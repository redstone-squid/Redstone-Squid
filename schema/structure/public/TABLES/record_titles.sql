CREATE TABLE public.record_titles (
    record_id bigint NOT NULL,
    title text NOT NULL,
    subtitle text,
    inline_name text NOT NULL,
    title_parts jsonb,
    title_diagnostics jsonb DEFAULT '[]'::jsonb NOT NULL,
    requested boolean DEFAULT false NOT NULL
);

COMMENT ON TABLE public.record_titles IS 'The current wording of one record.';

COMMENT ON COLUMN public.record_titles.requested IS 'Whether someone looked the category up, so rebuilds keep ranking it.';

ALTER TABLE ONLY public.record_titles
    ADD CONSTRAINT record_titles_pkey PRIMARY KEY (record_id);

ALTER TABLE ONLY public.record_titles
    ADD CONSTRAINT record_titles_record_id_fkey FOREIGN KEY (record_id) REFERENCES public.records(id) ON DELETE RESTRICT;

