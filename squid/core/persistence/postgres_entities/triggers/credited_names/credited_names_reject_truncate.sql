CREATE TRIGGER credited_names_reject_truncate
    BEFORE TRUNCATE ON public.credited_names
    FOR EACH STATEMENT
    EXECUTE FUNCTION public.capture_build_edit_trigger();
