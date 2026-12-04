CREATE TRIGGER record_timeline_current_enqueue_search_delete
    AFTER DELETE ON public.record_timeline_current
    REFERENCING OLD TABLE AS old_rows
    FOR EACH STATEMENT
    EXECUTE FUNCTION public.enqueue_timeline_search();
