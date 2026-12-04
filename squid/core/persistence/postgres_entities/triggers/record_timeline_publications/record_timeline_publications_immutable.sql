CREATE TRIGGER record_timeline_publications_immutable
    BEFORE UPDATE OR DELETE OR TRUNCATE ON public.record_timeline_publications
    FOR EACH STATEMENT
    EXECUTE FUNCTION public.reject_title_ledger_mutation();
