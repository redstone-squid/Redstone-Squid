CREATE TABLE public.tag_review_actions (
    id bigint NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    reviewer_id integer,
    kind text NOT NULL,
    name text NOT NULL,
    action text NOT NULL,
    target text,
    mapped bigint[] NOT NULL,
    failed bigint[] NOT NULL,
    tag_id bigint
);

COMMENT ON TABLE public.tag_review_actions IS 'One staff decision about a tag or an unmatched tag name, and the builds it changed.';

COMMENT ON COLUMN public.tag_review_actions.tag_id IS 'The proposal or tag decided on, or None for a name no one had proposed.';

ALTER TABLE ONLY public.tag_review_actions
    ADD CONSTRAINT tag_review_actions_pkey PRIMARY KEY (id);

CREATE INDEX tag_review_actions_tag_id_idx ON public.tag_review_actions USING btree (tag_id);

ALTER TABLE ONLY public.tag_review_actions
    ADD CONSTRAINT tag_review_actions_reviewer_id_fkey FOREIGN KEY (reviewer_id) REFERENCES public.accounts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.tag_review_actions
    ADD CONSTRAINT tag_review_actions_tag_id_fkey FOREIGN KEY (tag_id) REFERENCES public.tag_definitions(id) ON DELETE SET NULL;

