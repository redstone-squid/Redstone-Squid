CREATE TABLE public.conversation_entries (
    id bigint NOT NULL,
    conversation_id bigint NOT NULL,
    kind text NOT NULL,
    event text,
    author_account_id integer,
    from_staff boolean NOT NULL,
    signed_as_staff boolean DEFAULT false NOT NULL,
    body text,
    reasons jsonb DEFAULT '[]'::jsonb NOT NULL,
    revision bigint,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    field text,
    CONSTRAINT conversation_entries_body_check CHECK ((char_length(body) <= 2000)),
    CONSTRAINT conversation_entries_event_check CHECK ((((kind = 'event'::text) = (event IS NOT NULL)) AND ((kind = 'event'::text) OR (body IS NOT NULL)))),
    CONSTRAINT conversation_entries_event_kind_check CHECK ((event = ANY (ARRAY['approved'::text, 'rejected'::text, 'changes_requested'::text, 'resubmitted'::text, 'reopened'::text, 'edited'::text]))),
    CONSTRAINT conversation_entries_field_check CHECK (((field IS NULL) OR (kind <> 'event'::text))),
    CONSTRAINT conversation_entries_kind_check CHECK ((kind = ANY (ARRAY['message'::text, 'note'::text, 'event'::text]))),
    CONSTRAINT conversation_entries_signature_check CHECK (((NOT signed_as_staff) OR from_staff))
);

COMMENT ON TABLE public.conversation_entries IS 'A message, staff note or review event.

Messages and events never change. A note typed in the case forum follows its Discord message
when that is edited or deleted.';

COMMENT ON COLUMN public.conversation_entries.author_account_id IS 'None when Squid wrote the entry itself.';

COMMENT ON COLUMN public.conversation_entries.signed_as_staff IS 'Shown to participants as "Staff" rather than by name.';

COMMENT ON COLUMN public.conversation_entries.revision IS 'The build revision an event concerns.';

COMMENT ON COLUMN public.conversation_entries.field IS 'The edit-form field a message or note is about.';

ALTER TABLE ONLY public.conversation_entries
    ADD CONSTRAINT conversation_entries_pkey PRIMARY KEY (id);

CREATE INDEX conversation_entries_author_idx ON public.conversation_entries USING btree (author_account_id);

CREATE INDEX conversation_entries_conversation_idx ON public.conversation_entries USING btree (conversation_id, id);

ALTER TABLE ONLY public.conversation_entries
    ADD CONSTRAINT conversation_entries_author_account_id_fkey FOREIGN KEY (author_account_id) REFERENCES public.accounts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.conversation_entries
    ADD CONSTRAINT conversation_entries_conversation_id_fkey FOREIGN KEY (conversation_id) REFERENCES public.conversations(id) ON DELETE CASCADE;

