CREATE TABLE public.removed_creator_handles (
    digest text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

COMMENT ON TABLE public.removed_creator_handles IS 'A handle its owner asked us to remove, kept only as a keyed digest so nobody can suggest it again.';

ALTER TABLE ONLY public.removed_creator_handles
    ADD CONSTRAINT removed_creator_handles_pkey PRIMARY KEY (digest);

