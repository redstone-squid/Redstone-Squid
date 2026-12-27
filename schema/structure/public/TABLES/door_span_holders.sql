CREATE TABLE public.door_span_holders (
    record_id bigint NOT NULL,
    build_id bigint NOT NULL,
    headline boolean DEFAULT false NOT NULL
);

COMMENT ON TABLE public.door_span_holders IS 'A build that wins at least one opening of a current span record.';

COMMENT ON COLUMN public.door_span_holders.headline IS 'Whether no other record the build wins implies this one, as on its page.';

ALTER TABLE ONLY public.door_span_holders
    ADD CONSTRAINT door_span_holders_pkey PRIMARY KEY (record_id, build_id);

CREATE INDEX door_span_holders_build_idx ON public.door_span_holders USING btree (build_id);

ALTER TABLE ONLY public.door_span_holders
    ADD CONSTRAINT door_span_holders_record_id_fkey FOREIGN KEY (record_id) REFERENCES public.door_span_records(id) ON DELETE CASCADE;

