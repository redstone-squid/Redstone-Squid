CREATE TABLE public.discord_post_sends (
    id integer NOT NULL,
    resource_kind text NOT NULL,
    resource_key text NOT NULL,
    channel_id bigint NOT NULL,
    surface text NOT NULL,
    generation bigint NOT NULL,
    started_at timestamp with time zone DEFAULT now() NOT NULL
);

COMMENT ON TABLE public.discord_post_sends IS 'One Discord send whose returned message has yet to be registered.

The ID doubles as an invisible Discord component ID. Starting well above the
IDs Discord assigns to a layout lets a retry find this bot''s accepted message.';

ALTER TABLE ONLY public.discord_post_sends
    ADD CONSTRAINT discord_post_sends_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.discord_post_sends
    ADD CONSTRAINT discord_post_sends_resource_channel_key UNIQUE (resource_kind, resource_key, channel_id);

