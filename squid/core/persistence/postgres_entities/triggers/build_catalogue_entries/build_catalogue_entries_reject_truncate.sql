CREATE TRIGGER build_catalogue_entries_reject_truncate
    BEFORE TRUNCATE ON public.build_catalogue_entries
    FOR EACH STATEMENT
    EXECUTE FUNCTION public.capture_build_edit_trigger();
