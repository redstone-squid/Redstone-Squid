CREATE TRIGGER flying_machine_modes_reject_truncate
    BEFORE TRUNCATE ON public.flying_machine_modes
    FOR EACH STATEMENT
    EXECUTE FUNCTION public.capture_build_edit_trigger();
