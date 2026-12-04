CREATE TRIGGER record_timeline_current_enqueue_search_update
    AFTER UPDATE ON public.record_timeline_current
    REFERENCING OLD TABLE AS old_rows NEW TABLE AS new_rows
    FOR EACH STATEMENT
    EXECUTE FUNCTION public.enqueue_timeline_search();
