CREATE TABLE public.creators (
    id integer NOT NULL,
    public_id uuid DEFAULT gen_random_uuid() NOT NULL,
    account_id integer,
    merged_into_id integer,
    display_name text,
    bio text,
    pronouns text,
    links jsonb DEFAULT '[]'::jsonb NOT NULL,
    hidden boolean DEFAULT false NOT NULL,
    avatar_identity_id bigint,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT creators_bio_length CHECK (((bio IS NULL) OR ((char_length(bio) >= 1) AND (char_length(bio) <= 500)))),
    CONSTRAINT creators_display_name_length CHECK (((display_name IS NULL) OR ((char_length(display_name) >= 1) AND (char_length(display_name) <= 64)))),
    CONSTRAINT creators_display_name_trimmed CHECK (((display_name IS NULL) OR (display_name = btrim(display_name)))),
    CONSTRAINT creators_links_shape CHECK (((jsonb_typeof(links) = 'array'::text) AND (jsonb_array_length(links) <= 10))),
    CONSTRAINT creators_merged_has_no_account CHECK (((account_id IS NULL) OR (merged_into_id IS NULL))),
    CONSTRAINT creators_not_merged_into_itself CHECK ((merged_into_id <> id)),
    CONSTRAINT creators_pronouns_length CHECK (((pronouns IS NULL) OR ((char_length(pronouns) >= 1) AND (char_length(pronouns) <= 40))))
);

COMMENT ON TABLE public.creators IS 'A public person: their page and what it shows.

Every account has one until it is deleted, with the account''s own public ID. A creator without an account was merged
into another, and keeps its row so that old links lead to the survivor.';

COMMENT ON COLUMN public.creators.merged_into_id IS 'The creator this one was merged into, which is never itself merged.';

COMMENT ON COLUMN public.creators.display_name IS 'Public display name, independent of the names printed on builds.';

COMMENT ON COLUMN public.creators.links IS 'Published links, stored as a JSON array. Replace the tuple when editing links.';

COMMENT ON COLUMN public.creators.hidden IS 'Whether to hide the page. Names printed on builds stay, without leading to the creator.';

COMMENT ON COLUMN public.creators.avatar_identity_id IS 'Linked identity used for the avatar. Unlinking it clears this choice; writes check account ownership.';

ALTER TABLE ONLY public.creators
    ADD CONSTRAINT creators_account_id_key UNIQUE (account_id);

ALTER TABLE ONLY public.creators
    ADD CONSTRAINT creators_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.creators
    ADD CONSTRAINT creators_public_id_key UNIQUE (public_id);

CREATE INDEX creators_avatar_identity_idx ON public.creators USING btree (avatar_identity_id);

CREATE INDEX creators_merged_into_idx ON public.creators USING btree (merged_into_id);

ALTER TABLE ONLY public.creators
    ADD CONSTRAINT creators_account_fkey FOREIGN KEY (account_id, public_id) REFERENCES public.accounts(id, public_account_id) ON DELETE CASCADE;

ALTER TABLE ONLY public.creators
    ADD CONSTRAINT creators_avatar_identity_id_fkey FOREIGN KEY (avatar_identity_id) REFERENCES public.account_identities(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.creators
    ADD CONSTRAINT creators_merged_into_id_fkey FOREIGN KEY (merged_into_id) REFERENCES public.creators(id) ON DELETE CASCADE;

