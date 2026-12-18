CREATE TABLE public.conversation_deliveries (
    entry_id bigint NOT NULL,
    thread_id bigint NOT NULL,
    message_id bigint,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

COMMENT ON TABLE public.conversation_deliveries IS 'An entry''s message in its case forum post.

The row is written before the bot sends, so a restart resends with the same nonce rather
than posting twice. `message_id` stays null until Discord accepts the message. A note typed
in the forum is recorded as already delivered.';

ALTER TABLE ONLY public.conversation_deliveries
    ADD CONSTRAINT conversation_deliveries_message_id_key UNIQUE (message_id);

ALTER TABLE ONLY public.conversation_deliveries
    ADD CONSTRAINT conversation_deliveries_pkey PRIMARY KEY (entry_id);

ALTER TABLE ONLY public.conversation_deliveries
    ADD CONSTRAINT conversation_deliveries_entry_id_fkey FOREIGN KEY (entry_id) REFERENCES public.conversation_entries(id) ON DELETE CASCADE;

