CREATE TRIGGER record_version_aliases_enqueue_search_update
    AFTER UPDATE ON public.record_version_aliases
    REFERENCING OLD TABLE AS old_rows NEW TABLE AS new_rows
    FOR EACH STATEMENT
    EXECUTE FUNCTION public.enqueue_alias_search();
