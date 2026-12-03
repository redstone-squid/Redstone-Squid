CREATE TABLE public.record_choice_cache (
    id boolean NOT NULL,
    generation bigint NOT NULL,
    invalidated_by text,
    java jsonb,
    bedrock jsonb,
    CONSTRAINT record_choice_cache_singleton CHECK (id)
);

COMMENT ON TABLE public.record_choice_cache IS 'The count payloads for the default all-time door listings.';

ALTER TABLE ONLY public.record_choice_cache
    ADD CONSTRAINT record_choice_cache_pkey PRIMARY KEY (id);

