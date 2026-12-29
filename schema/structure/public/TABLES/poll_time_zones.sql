CREATE TABLE public.poll_time_zones (
    account_id integer NOT NULL,
    zone text NOT NULL
);

COMMENT ON TABLE public.poll_time_zones IS 'The author''s preferred time zone for poll scheduling.';

ALTER TABLE ONLY public.poll_time_zones
    ADD CONSTRAINT poll_time_zones_pkey PRIMARY KEY (account_id);

ALTER TABLE ONLY public.poll_time_zones
    ADD CONSTRAINT poll_time_zones_account_id_fkey FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

