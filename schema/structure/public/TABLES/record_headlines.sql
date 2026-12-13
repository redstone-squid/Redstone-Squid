CREATE TABLE public.record_headlines (
    build_id bigint NOT NULL,
    title_id bigint NOT NULL
);

COMMENT ON TABLE public.record_headlines IS 'Titles a build holds now without holding a broader one, in some scope.';

ALTER TABLE ONLY public.record_headlines
    ADD CONSTRAINT record_headlines_pkey PRIMARY KEY (build_id, title_id);

CREATE INDEX ix_record_headlines_title_id ON public.record_headlines USING btree (title_id);

ALTER TABLE ONLY public.record_headlines
    ADD CONSTRAINT record_headlines_title_id_fkey FOREIGN KEY (title_id) REFERENCES public.record_timeline_titles(id) ON DELETE CASCADE;

