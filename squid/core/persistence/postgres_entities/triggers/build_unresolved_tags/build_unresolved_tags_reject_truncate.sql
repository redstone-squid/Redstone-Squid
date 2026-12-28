CREATE TRIGGER build_unresolved_tags_reject_truncate
    BEFORE TRUNCATE ON public.build_unresolved_tags
    FOR EACH STATEMENT
    EXECUTE FUNCTION public.capture_build_edit_trigger();
