CREATE TABLE public.creator_suggestions (
    id integer NOT NULL,
    creator_id integer,
    display_name text,
    handles jsonb DEFAULT '[]'::jsonb NOT NULL,
    removed_handles jsonb DEFAULT '[]'::jsonb NOT NULL,
    selected_credits jsonb DEFAULT '{}'::jsonb NOT NULL,
    approved_credit_ids jsonb DEFAULT '[]'::jsonb NOT NULL,
    merge_creator_id integer,
    source text DEFAULT ''::text NOT NULL,
    build_id bigint,
    suggested_by_account_id integer,
    owner_agreed_at timestamp with time zone,
    from_link boolean DEFAULT false NOT NULL,
    status text NOT NULL,
    resolved_at timestamp with time zone,
    resolved_by_account_id integer,
    undone_at timestamp with time zone,
    undone_by_account_id integer,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT creator_suggestions_merges_another CHECK ((merge_creator_id <> creator_id)),
    CONSTRAINT creator_suggestions_resolved CHECK (((status = 'pending'::text) = (resolved_at IS NULL))),
    CONSTRAINT creator_suggestions_source_length CHECK ((char_length(source) <= 1000)),
    CONSTRAINT creator_suggestions_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'approved'::text, 'rejected'::text])))
);

COMMENT ON TABLE public.creator_suggestions IS 'A change to a creator: who asked for it, why, and what staff decided.

Staff edits are filed already approved, so a creator''s approved suggestions are its history. One
suggestion can change several things: staff decide each handle and credit separately.';

COMMENT ON COLUMN public.creator_suggestions.creator_id IS 'The creator to change. Null once a rejected new creator, or a deleted account''s, is gone.';

COMMENT ON COLUMN public.creator_suggestions.display_name IS 'A new creator''s name, or a better one for an existing creator.';

COMMENT ON COLUMN public.creator_suggestions.selected_credits IS 'Credits to give the creator, by ID, with the owner each had when this was filed.';

COMMENT ON COLUMN public.creator_suggestions.merge_creator_id IS 'Another page about the same person, to merge into `creator_id`.';

COMMENT ON COLUMN public.creator_suggestions.source IS 'Where the suggester learned this: a link or a short explanation.';

COMMENT ON COLUMN public.creator_suggestions.build_id IS 'The build whose submission came with this suggestion.';

COMMENT ON COLUMN public.creator_suggestions.owner_agreed_at IS 'When the owner of the claimed page in a merge said both pages are theirs.';

COMMENT ON COLUMN public.creator_suggestions.from_link IS 'The account linked an ID the other page already had, so its owner settles this without review.';

COMMENT ON COLUMN public.creator_suggestions.undone_at IS 'When staff undid the merge this approved.';

ALTER TABLE ONLY public.creator_suggestions
    ADD CONSTRAINT creator_suggestions_pkey PRIMARY KEY (id);

CREATE INDEX creator_suggestions_build_idx ON public.creator_suggestions USING btree (build_id);

CREATE INDEX creator_suggestions_creator_idx ON public.creator_suggestions USING btree (creator_id);

CREATE INDEX creator_suggestions_merge_creator_idx ON public.creator_suggestions USING btree (merge_creator_id);

CREATE INDEX creator_suggestions_pending_idx ON public.creator_suggestions USING btree (created_at, id) WHERE (status = 'pending'::text);

CREATE INDEX creator_suggestions_resolved_by_idx ON public.creator_suggestions USING btree (resolved_by_account_id);

CREATE INDEX creator_suggestions_suggested_by_idx ON public.creator_suggestions USING btree (suggested_by_account_id);

CREATE INDEX creator_suggestions_undone_by_idx ON public.creator_suggestions USING btree (undone_by_account_id);

ALTER TABLE ONLY public.creator_suggestions
    ADD CONSTRAINT creator_suggestions_build_id_fkey FOREIGN KEY (build_id) REFERENCES public.builds(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.creator_suggestions
    ADD CONSTRAINT creator_suggestions_creator_id_fkey FOREIGN KEY (creator_id) REFERENCES public.creators(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.creator_suggestions
    ADD CONSTRAINT creator_suggestions_merge_creator_id_fkey FOREIGN KEY (merge_creator_id) REFERENCES public.creators(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.creator_suggestions
    ADD CONSTRAINT creator_suggestions_resolved_by_fkey FOREIGN KEY (resolved_by_account_id) REFERENCES public.accounts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.creator_suggestions
    ADD CONSTRAINT creator_suggestions_suggested_by_fkey FOREIGN KEY (suggested_by_account_id) REFERENCES public.accounts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.creator_suggestions
    ADD CONSTRAINT creator_suggestions_undone_by_fkey FOREIGN KEY (undone_by_account_id) REFERENCES public.accounts(id) ON DELETE SET NULL;

