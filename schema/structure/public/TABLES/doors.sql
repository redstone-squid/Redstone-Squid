CREATE TABLE public.doors (
    build_id bigint NOT NULL,
    orientation text DEFAULT 'Door'::text NOT NULL,
    scaling jsonb,
    CONSTRAINT doors_scaling_check CHECK (((scaling IS NULL) OR ((((scaling -> 'schema_version'::text) = '1'::jsonb) AND ((scaling ->> 'kind'::text) = ANY (ARRAY['expandable'::text, 'tileable'::text]))) IS TRUE)))
);

COMMENT ON TABLE public.doors IS 'A door build with specific dimensions and timing information.';

COMMENT ON COLUMN public.doors.scaling IS 'How an expandable or tileable door grows, with its example. Its own measurement columns are null.';

ALTER TABLE ONLY public.doors
    ADD CONSTRAINT doors_pkey PRIMARY KEY (build_id);

CREATE TRIGGER doors_capture_edit BEFORE INSERT OR DELETE OR UPDATE ON public.doors FOR EACH ROW EXECUTE FUNCTION public.capture_build_edit_trigger();

CREATE CONSTRAINT TRIGGER doors_category_subtype_check AFTER INSERT OR DELETE OR UPDATE OF build_id ON public.doors DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.enforce_build_category_subtype();

CREATE TRIGGER doors_enqueue_build_change AFTER INSERT OR DELETE OR UPDATE ON public.doors FOR EACH ROW EXECUTE FUNCTION public.enqueue_build_change();

CREATE TRIGGER doors_reject_truncate BEFORE TRUNCATE ON public.doors FOR EACH STATEMENT EXECUTE FUNCTION public.capture_build_edit_trigger();

ALTER TABLE ONLY public.doors
    ADD CONSTRAINT doors_build_id_fkey FOREIGN KEY (build_id) REFERENCES public.entrances(build_id) ON DELETE CASCADE;

