CREATE TABLE public.record_listing_revisions (
    source text NOT NULL,
    revision uuid DEFAULT gen_random_uuid() NOT NULL
);

ALTER TABLE ONLY public.record_listing_revisions
    ADD CONSTRAINT record_listing_revisions_pkey PRIMARY KEY (source);

