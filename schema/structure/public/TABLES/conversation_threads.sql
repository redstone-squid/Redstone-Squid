CREATE TABLE public.conversation_threads (
    conversation_id bigint NOT NULL,
    thread_id bigint NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

COMMENT ON TABLE public.conversation_threads IS 'The case forum post that mirrors a conversation on Discord.';

ALTER TABLE ONLY public.conversation_threads
    ADD CONSTRAINT conversation_threads_pkey PRIMARY KEY (conversation_id);

ALTER TABLE ONLY public.conversation_threads
    ADD CONSTRAINT conversation_threads_thread_id_key UNIQUE (thread_id);

ALTER TABLE ONLY public.conversation_threads
    ADD CONSTRAINT conversation_threads_conversation_id_fkey FOREIGN KEY (conversation_id) REFERENCES public.conversations(id) ON DELETE CASCADE;

