CREATE TABLE public.discord_locale_preferences (
    discord_id bigint NOT NULL,
    locale text NOT NULL
);

COMMENT ON TABLE public.discord_locale_preferences IS 'Language for private bot replies to a Discord user.';

ALTER TABLE ONLY public.discord_locale_preferences
    ADD CONSTRAINT discord_locale_preferences_pkey PRIMARY KEY (discord_id);

