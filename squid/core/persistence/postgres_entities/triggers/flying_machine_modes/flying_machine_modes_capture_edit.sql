CREATE TRIGGER flying_machine_modes_capture_edit
    BEFORE INSERT OR UPDATE OR DELETE ON public.flying_machine_modes
    FOR EACH ROW
    EXECUTE FUNCTION public.capture_build_edit_trigger();
