CREATE TABLE public.published_record_categories (
    version_scope text NOT NULL,
    category_key text NOT NULL,
    build_kind text NOT NULL,
    door_size text,
    catalogue_order bigint[] NOT NULL,
    criteria text[] NOT NULL,
    changed_at timestamp with time zone NOT NULL
);

ALTER TABLE ONLY public.published_record_categories
    ADD CONSTRAINT published_record_categories_pkey PRIMARY KEY (version_scope, category_key);

CREATE INDEX published_categories_catalogue_idx ON public.published_record_categories USING btree (version_scope, build_kind, catalogue_order, category_key);

