CREATE TRIGGER door_region_attempts_immutable
    BEFORE UPDATE OR DELETE OR TRUNCATE ON public.door_region_attempts
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_title_ledger_mutation();
