CREATE TRIGGER build_catalogue_entries_capture_edit
    BEFORE INSERT OR UPDATE OR DELETE ON public.build_catalogue_entries
    FOR EACH ROW
    EXECUTE FUNCTION public.capture_build_edit_trigger();
