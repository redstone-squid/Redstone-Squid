CREATE TRIGGER record_timeline_current_enqueue_search_insert
    AFTER INSERT ON public.record_timeline_current
    REFERENCING NEW TABLE AS new_rows
    FOR EACH STATEMENT
    EXECUTE FUNCTION public.enqueue_timeline_search();
