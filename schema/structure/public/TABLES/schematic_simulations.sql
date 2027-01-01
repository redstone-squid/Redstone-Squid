CREATE TABLE public.schematic_simulations (
    schematic_id bigint NOT NULL,
    kind text NOT NULL,
    engine text NOT NULL,
    engine_version text NOT NULL,
    result jsonb NOT NULL,
    CONSTRAINT schematic_simulations_kind_check CHECK ((kind = ANY (ARRAY['door'::text, 'flight'::text])))
);

COMMENT ON TABLE public.schematic_simulations IS 'What one engine observed when it ran an attached schematic. It never changes what the build declares.';

COMMENT ON COLUMN public.schematic_simulations.kind IS 'What the run was read as, which decides the shape of `result`.';

COMMENT ON COLUMN public.schematic_simulations.engine IS 'The simulator, such as `nucleation` or `Java 26.3 (dryhb C)`. Each keeps its own result, so they can be compared.';

COMMENT ON COLUMN public.schematic_simulations.engine_version IS 'The simulator''s release or a digest of its code. Empty if it has neither.';

COMMENT ON COLUMN public.schematic_simulations.result IS 'A door''s timing with the control uses that reproduce it, or a flying machine''s movement modes and the launch behind each.';

ALTER TABLE ONLY public.schematic_simulations
    ADD CONSTRAINT schematic_simulations_pkey PRIMARY KEY (schematic_id, kind, engine);

ALTER TABLE ONLY public.schematic_simulations
    ADD CONSTRAINT schematic_simulations_schematic_id_fkey FOREIGN KEY (schematic_id) REFERENCES public.build_schematics(id) ON DELETE CASCADE;

