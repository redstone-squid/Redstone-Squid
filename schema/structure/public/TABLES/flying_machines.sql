CREATE TABLE public.flying_machines (
    build_id bigint NOT NULL,
    piston_count integer
);

COMMENT ON TABLE public.flying_machines IS 'A machine that keeps moving by itself.';

COMMENT ON COLUMN public.flying_machines.piston_count IS 'Normal and sticky pistons in the primary schematic. Null when its blocks are not all known.';

ALTER TABLE ONLY public.flying_machines
    ADD CONSTRAINT flying_machines_pkey PRIMARY KEY (build_id);

CREATE TRIGGER flying_machines_capture_edit BEFORE INSERT OR DELETE OR UPDATE ON public.flying_machines FOR EACH ROW EXECUTE FUNCTION public.capture_build_edit_trigger();

CREATE CONSTRAINT TRIGGER flying_machines_category_subtype_check AFTER INSERT OR DELETE OR UPDATE OF build_id ON public.flying_machines DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.enforce_build_category_subtype();

CREATE TRIGGER flying_machines_reject_truncate BEFORE TRUNCATE ON public.flying_machines FOR EACH STATEMENT EXECUTE FUNCTION public.capture_build_edit_trigger();

ALTER TABLE ONLY public.flying_machines
    ADD CONSTRAINT flying_machines_build_id_fkey FOREIGN KEY (build_id) REFERENCES public.builds(id) ON DELETE CASCADE;

