CREATE TABLE public.entrances (
    build_id bigint NOT NULL,
    door_width integer,
    door_height integer,
    door_depth integer,
    opening_time bigint,
    closing_time bigint,
    opening_visible_time bigint,
    closing_visible_time bigint,
    opening_reset_time bigint,
    closing_reset_time bigint
);

COMMENT ON TABLE public.entrances IS 'An entrance build.';

ALTER TABLE ONLY public.entrances
    ADD CONSTRAINT entrances_pkey PRIMARY KEY (build_id);

CREATE TRIGGER entrances_capture_edit BEFORE INSERT OR DELETE OR UPDATE ON public.entrances FOR EACH ROW EXECUTE FUNCTION public.capture_build_edit_trigger();

CREATE CONSTRAINT TRIGGER entrances_category_subtype_check AFTER INSERT OR DELETE OR UPDATE OF build_id ON public.entrances DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.enforce_build_category_subtype();

CREATE TRIGGER entrances_enqueue_build_change AFTER INSERT OR DELETE OR UPDATE ON public.entrances FOR EACH ROW EXECUTE FUNCTION public.enqueue_build_change();

CREATE TRIGGER entrances_reject_truncate BEFORE TRUNCATE ON public.entrances FOR EACH STATEMENT EXECUTE FUNCTION public.capture_build_edit_trigger();

ALTER TABLE ONLY public.entrances
    ADD CONSTRAINT entrances_build_id_fkey FOREIGN KEY (build_id) REFERENCES public.builds(id) ON DELETE CASCADE;

