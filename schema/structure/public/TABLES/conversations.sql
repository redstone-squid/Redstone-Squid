CREATE TABLE public.conversations (
    id bigint NOT NULL,
    subject_kind text NOT NULL,
    subject_key text NOT NULL,
    awaiting text,
    decision text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT conversations_awaiting_check CHECK ((awaiting = ANY (ARRAY['staff'::text, 'author'::text]))),
    CONSTRAINT conversations_decision_check CHECK ((decision = ANY (ARRAY['approved'::text, 'rejected'::text, 'changes_requested'::text]))),
    CONSTRAINT conversations_subject_kind_check CHECK ((subject_kind = ANY (ARRAY['build'::text, 'build_edit'::text])))
);

COMMENT ON TABLE public.conversations IS 'One review subject''s timeline, with who it waits on.';

COMMENT ON COLUMN public.conversations.decision IS 'The staff decision in force; None while staff have not decided.';

ALTER TABLE ONLY public.conversations
    ADD CONSTRAINT conversations_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.conversations
    ADD CONSTRAINT conversations_subject_key UNIQUE (subject_kind, subject_key);

CREATE INDEX conversations_awaiting_idx ON public.conversations USING btree (awaiting, updated_at) WHERE (awaiting IS NOT NULL);

