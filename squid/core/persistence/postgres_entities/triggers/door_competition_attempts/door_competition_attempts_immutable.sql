CREATE TRIGGER door_competition_attempts_immutable
    BEFORE UPDATE OR DELETE OR TRUNCATE ON public.door_competition_attempts
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_title_ledger_mutation();
