CREATE TRIGGER build_unresolved_tags_capture_edit
    BEFORE INSERT OR UPDATE OR DELETE ON public.build_unresolved_tags
    FOR EACH ROW
    EXECUTE FUNCTION public.capture_build_edit_trigger();
