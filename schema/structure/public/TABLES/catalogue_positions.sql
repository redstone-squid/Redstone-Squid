CREATE TABLE public.catalogue_positions (
    id uuid NOT NULL,
    "position" jsonb NOT NULL,
    saved_at timestamp with time zone NOT NULL
);

COMMENT ON TABLE public.catalogue_positions IS 'Where an expired catalogue screen was, for its Continue button. Kept for a week.';

ALTER TABLE ONLY public.catalogue_positions
    ADD CONSTRAINT catalogue_positions_pkey PRIMARY KEY (id);

CREATE INDEX catalogue_positions_saved_at_idx ON public.catalogue_positions USING btree (saved_at);

