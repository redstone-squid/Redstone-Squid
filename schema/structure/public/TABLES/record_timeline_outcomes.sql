CREATE TABLE public.record_timeline_outcomes (
    id bigint NOT NULL,
    digest bytea NOT NULL,
    payload jsonb NOT NULL
);

COMMENT ON TABLE public.record_timeline_outcomes IS 'One distinct record result shared across periods and releases.';

ALTER TABLE ONLY public.record_timeline_outcomes
    ADD CONSTRAINT record_timeline_outcomes_digest_key UNIQUE (digest);

ALTER TABLE ONLY public.record_timeline_outcomes
    ADD CONSTRAINT record_timeline_outcomes_pkey PRIMARY KEY (id);

