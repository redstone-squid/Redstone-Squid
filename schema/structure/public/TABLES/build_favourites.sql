CREATE TABLE public.build_favourites (
    account_id integer NOT NULL,
    build_id bigint NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

COMMENT ON TABLE public.build_favourites IS 'A private build bookmark owned by an account.';

ALTER TABLE ONLY public.build_favourites
    ADD CONSTRAINT build_favourites_pkey PRIMARY KEY (account_id, build_id);

CREATE INDEX ix_build_favourites_build_id ON public.build_favourites USING btree (build_id);

CREATE INDEX ix_build_favourites_newest ON public.build_favourites USING btree (account_id, created_at DESC, build_id DESC);

ALTER TABLE ONLY public.build_favourites
    ADD CONSTRAINT build_favourites_account_id_fkey FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.build_favourites
    ADD CONSTRAINT build_favourites_build_id_fkey FOREIGN KEY (build_id) REFERENCES public.builds(id) ON DELETE CASCADE;

