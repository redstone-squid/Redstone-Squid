CREATE TABLE public.conversations (
    id bigint NOT NULL,
    awaiting text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    build_id bigint NOT NULL,
    edit_submission_id uuid,
    CONSTRAINT conversations_awaiting_check CHECK ((awaiting = ANY (ARRAY['staff'::text, 'author'::text])))
);

COMMENT ON TABLE public.conversations IS 'A build''s own review, or one proposed edit to it, with who it waits on.';

COMMENT ON COLUMN public.conversations.edit_submission_id IS 'The proposed edit; None for the build''s own review.';

ALTER TABLE ONLY public.conversations
    ADD CONSTRAINT conversations_edit_submission_id_key UNIQUE (edit_submission_id);

ALTER TABLE ONLY public.conversations
    ADD CONSTRAINT conversations_pkey PRIMARY KEY (id);

CREATE INDEX conversations_awaiting_idx ON public.conversations USING btree (awaiting, updated_at) WHERE (awaiting IS NOT NULL);

CREATE UNIQUE INDEX conversations_build_key ON public.conversations USING btree (build_id) WHERE (edit_submission_id IS NULL);

ALTER TABLE ONLY public.conversations
    ADD CONSTRAINT conversations_build_id_fkey FOREIGN KEY (build_id) REFERENCES public.builds(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.conversations
    ADD CONSTRAINT conversations_edit_submission_id_fkey FOREIGN KEY (edit_submission_id) REFERENCES public.build_submissions(id) ON DELETE CASCADE;

