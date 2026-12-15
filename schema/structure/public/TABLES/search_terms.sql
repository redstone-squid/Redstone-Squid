CREATE TABLE public.search_terms (
    term text NOT NULL,
    grams text[] NOT NULL
);

COMMENT ON TABLE public.search_terms IS 'A term that some document has contained, so queries can find close spellings of a word.

Rows are only added. A term no document still contains matches nothing, so it costs
nothing but a row.';

ALTER TABLE ONLY public.search_terms
    ADD CONSTRAINT search_terms_pkey PRIMARY KEY (term);

CREATE INDEX search_terms_grams_idx ON public.search_terms USING gin (grams);

CREATE INDEX search_terms_prefix_idx ON public.search_terms USING btree (term text_pattern_ops);

