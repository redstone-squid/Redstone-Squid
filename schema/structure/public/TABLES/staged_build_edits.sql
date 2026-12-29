CREATE TABLE public.staged_build_edits (
    account_id integer NOT NULL,
    build_id bigint NOT NULL,
    answers jsonb NOT NULL,
    saved_at timestamp with time zone NOT NULL
);

COMMENT ON TABLE public.staged_build_edits IS 'Unsaved changes from a build editor, restored when its owner reopens it. Kept for a week.';

ALTER TABLE ONLY public.staged_build_edits
    ADD CONSTRAINT staged_build_edits_pkey PRIMARY KEY (account_id, build_id);

CREATE INDEX staged_build_edits_build_id_idx ON public.staged_build_edits USING btree (build_id);

CREATE INDEX staged_build_edits_saved_at_idx ON public.staged_build_edits USING btree (saved_at);

ALTER TABLE ONLY public.staged_build_edits
    ADD CONSTRAINT staged_build_edits_account_id_fkey FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.staged_build_edits
    ADD CONSTRAINT staged_build_edits_build_id_fkey FOREIGN KEY (build_id) REFERENCES public.builds(id) ON DELETE CASCADE;

