CREATE TABLE public.tag_review_actions (
    id bigint NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    reviewer_id integer,
    kind text NOT NULL,
    name text NOT NULL,
    action text NOT NULL,
    target text,
    mapped bigint[] NOT NULL,
    failed bigint[] NOT NULL
);

ALTER TABLE ONLY public.tag_review_actions
    ADD CONSTRAINT tag_review_actions_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.tag_review_actions
    ADD CONSTRAINT tag_review_actions_reviewer_id_fkey FOREIGN KEY (reviewer_id) REFERENCES public.accounts(id) ON DELETE SET NULL;

