CREATE TABLE public.collections (
    id uuid NOT NULL,
    owner_account_id integer NOT NULL,
    title text NOT NULL,
    visibility character varying(8) NOT NULL,
    revision integer NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    description text,
    CONSTRAINT collections_description_length CHECK ((length(description) <= 500)),
    CONSTRAINT collections_title_length CHECK (((length(btrim(title)) >= 1) AND (length(btrim(title)) <= 160))),
    CONSTRAINT collections_visibility_check CHECK (((visibility)::text = ANY ((ARRAY['private'::character varying, 'unlisted'::character varying, 'public'::character varying])::text[])))
);

COMMENT ON TABLE public.collections IS 'An account''s ordered catalogue collection.';

ALTER TABLE ONLY public.collections
    ADD CONSTRAINT collections_pkey PRIMARY KEY (id);

CREATE INDEX ix_collections_owner_account_id ON public.collections USING btree (owner_account_id);

ALTER TABLE ONLY public.collections
    ADD CONSTRAINT collections_owner_account_id_fkey FOREIGN KEY (owner_account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

