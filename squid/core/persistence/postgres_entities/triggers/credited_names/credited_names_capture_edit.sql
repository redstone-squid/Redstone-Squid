CREATE TRIGGER credited_names_capture_edit
    BEFORE INSERT OR UPDATE OR DELETE ON public.credited_names
    FOR EACH ROW
    EXECUTE FUNCTION public.capture_build_edit_trigger();
