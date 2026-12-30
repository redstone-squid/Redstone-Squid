CREATE TABLE public.record_headlines (
    build_id bigint NOT NULL,
    record_id bigint NOT NULL
);

COMMENT ON TABLE public.record_headlines IS 'Records a build holds now without holding a broader one, in some scope.';

ALTER TABLE ONLY public.record_headlines
    ADD CONSTRAINT record_headlines_pkey PRIMARY KEY (build_id, record_id);

CREATE INDEX ix_record_headlines_record_id ON public.record_headlines USING btree (record_id);

ALTER TABLE ONLY public.record_headlines
    ADD CONSTRAINT record_headlines_record_id_fkey FOREIGN KEY (record_id) REFERENCES public.records(id) ON DELETE CASCADE;

