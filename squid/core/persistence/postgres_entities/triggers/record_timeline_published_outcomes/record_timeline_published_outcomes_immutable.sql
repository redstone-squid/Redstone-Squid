CREATE TRIGGER record_timeline_published_outcomes_immutable
    BEFORE UPDATE OR DELETE OR TRUNCATE ON public.record_timeline_published_outcomes
    FOR EACH STATEMENT
    EXECUTE FUNCTION public.reject_title_ledger_mutation();
