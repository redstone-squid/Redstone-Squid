CREATE TABLE public.saved_filters (
    id uuid NOT NULL,
    account_id integer NOT NULL,
    listing character varying(7) NOT NULL,
    name text NOT NULL,
    query text NOT NULL,
    is_default boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT saved_filters_listing_check CHECK (((listing)::text = ANY ((ARRAY['builds'::character varying, 'records'::character varying])::text[]))),
    CONSTRAINT saved_filters_name_length CHECK (((length(btrim(name)) >= 1) AND (length(btrim(name)) <= 80))),
    CONSTRAINT saved_filters_query_length CHECK ((length(query) <= 4000))
);

COMMENT ON TABLE public.saved_filters IS 'A named filter an account keeps for one of the website''s listings.';

COMMENT ON COLUMN public.saved_filters.query IS 'The listing page''s URL query. The website drops fields it no longer knows when opening it.';

COMMENT ON COLUMN public.saved_filters.is_default IS 'Whether the website''s link to the listing opens this filter.';

ALTER TABLE ONLY public.saved_filters
    ADD CONSTRAINT saved_filters_name_key UNIQUE (account_id, listing, name);

ALTER TABLE ONLY public.saved_filters
    ADD CONSTRAINT saved_filters_pkey PRIMARY KEY (id);

CREATE UNIQUE INDEX saved_filters_default_key ON public.saved_filters USING btree (account_id, listing) WHERE is_default;

ALTER TABLE ONLY public.saved_filters
    ADD CONSTRAINT saved_filters_account_id_fkey FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

