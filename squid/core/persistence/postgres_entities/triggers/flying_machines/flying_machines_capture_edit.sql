CREATE TRIGGER flying_machines_capture_edit
    BEFORE INSERT OR UPDATE OR DELETE ON public.flying_machines
    FOR EACH ROW
    EXECUTE FUNCTION public.capture_build_edit_trigger();
