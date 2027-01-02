CREATE TABLE public.record_input_generations (
    build_kind text NOT NULL,
    generation bigint DEFAULT 1 NOT NULL,
    frontier_baselined boolean DEFAULT false NOT NULL,
    rules_revision_id bigint,
    tags_digest text,
    CONSTRAINT record_input_generations_generation_check CHECK ((generation >= 0)),
    CONSTRAINT record_input_generations_kind_check CHECK ((build_kind = ANY (ARRAY['door'::text, 'extender'::text, 'entrance'::text, 'utility'::text, 'flying_machine'::text])))
);

COMMENT ON TABLE public.record_input_generations IS 'A permanent per-kind counter changed atomically with record invalidation.';

COMMENT ON COLUMN public.record_input_generations.rules_revision_id IS 'The rules that the kind''s records are published under.';

COMMENT ON COLUMN public.record_input_generations.tags_digest IS 'The official tag declarations the kind was last queued for.';

ALTER TABLE ONLY public.record_input_generations
    ADD CONSTRAINT record_input_generations_pkey PRIMARY KEY (build_kind);

ALTER TABLE ONLY public.record_input_generations
    ADD CONSTRAINT record_input_generations_rules_revision_id_fkey FOREIGN KEY (rules_revision_id) REFERENCES public.rules_revisions(id) ON DELETE RESTRICT;

