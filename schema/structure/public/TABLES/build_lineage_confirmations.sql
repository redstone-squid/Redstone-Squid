CREATE TABLE public.build_lineage_confirmations (
    build_id bigint NOT NULL,
    revision bigint NOT NULL,
    account_id integer,
    confirmed_at timestamp with time zone DEFAULT now() NOT NULL
);

COMMENT ON TABLE public.build_lineage_confirmations IS 'A credited creator confirmed the source and change note on this build revision.';

ALTER TABLE ONLY public.build_lineage_confirmations
    ADD CONSTRAINT build_lineage_confirmations_pkey PRIMARY KEY (build_id);

CREATE INDEX build_lineage_confirmations_account_idx ON public.build_lineage_confirmations USING btree (account_id);

ALTER TABLE ONLY public.build_lineage_confirmations
    ADD CONSTRAINT build_lineage_confirmations_account_id_fkey FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.build_lineage_confirmations
    ADD CONSTRAINT build_lineage_confirmations_build_id_fkey FOREIGN KEY (build_id) REFERENCES public.builds(id) ON DELETE CASCADE;

