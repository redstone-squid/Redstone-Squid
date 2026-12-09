CREATE TABLE public.discord_title_preferences (
    discord_id bigint NOT NULL,
    title_baseline bigint[] NOT NULL
);

COMMENT ON TABLE public.discord_title_preferences IS 'Title preference for a Discord identity without a linked account.';

ALTER TABLE ONLY public.discord_title_preferences
    ADD CONSTRAINT discord_title_preferences_pkey PRIMARY KEY (discord_id);

