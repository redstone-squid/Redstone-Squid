CREATE TABLE public.multi_size_record_holders (
    record_id bigint NOT NULL,
    build_id bigint NOT NULL,
    headline boolean DEFAULT false NOT NULL
);

COMMENT ON TABLE public.multi_size_record_holders IS 'A build that wins at least one opening of a current multi-size record.';

COMMENT ON COLUMN public.multi_size_record_holders.headline IS 'Whether no other record the build wins implies this one, as on its page.';

ALTER TABLE ONLY public.multi_size_record_holders
    ADD CONSTRAINT multi_size_record_holders_pkey PRIMARY KEY (record_id, build_id);

CREATE INDEX multi_size_record_holders_build_idx ON public.multi_size_record_holders USING btree (build_id);

ALTER TABLE ONLY public.multi_size_record_holders
    ADD CONSTRAINT multi_size_record_holders_record_id_fkey FOREIGN KEY (record_id) REFERENCES public.multi_size_records(id) ON DELETE CASCADE;

