CREATE TRIGGER title_ledger_immutable
    BEFORE UPDATE OR DELETE OR TRUNCATE ON public.title_ledger
    FOR EACH STATEMENT
    EXECUTE FUNCTION public.reject_title_ledger_mutation();
