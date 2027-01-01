CREATE TRIGGER flying_machines_reject_truncate
    BEFORE TRUNCATE ON public.flying_machines
    FOR EACH STATEMENT
    EXECUTE FUNCTION public.capture_build_edit_trigger();
