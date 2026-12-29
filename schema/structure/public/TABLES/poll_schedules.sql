CREATE TABLE public.poll_schedules (
    id bigint NOT NULL,
    account_id integer NOT NULL,
    discord_id bigint NOT NULL,
    guild_id bigint NOT NULL,
    channel_id bigint NOT NULL,
    starts timestamp with time zone NOT NULL,
    next_attempt timestamp with time zone,
    failures integer NOT NULL,
    settings jsonb NOT NULL
);

COMMENT ON TABLE public.poll_schedules IS 'Private poll drafts awaiting publication.';

ALTER TABLE ONLY public.poll_schedules
    ADD CONSTRAINT poll_schedules_pkey PRIMARY KEY (id);

CREATE INDEX ix_poll_schedules_guild_id ON public.poll_schedules USING btree (guild_id);

CREATE INDEX ix_poll_schedules_next_attempt ON public.poll_schedules USING btree (next_attempt);

ALTER TABLE ONLY public.poll_schedules
    ADD CONSTRAINT poll_schedules_account_id_fkey FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

