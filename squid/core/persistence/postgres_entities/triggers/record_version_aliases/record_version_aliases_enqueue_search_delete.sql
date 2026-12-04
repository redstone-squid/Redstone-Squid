CREATE TRIGGER record_version_aliases_enqueue_search_delete
    AFTER DELETE ON public.record_version_aliases
    REFERENCING OLD TABLE AS old_rows
    FOR EACH STATEMENT
    EXECUTE FUNCTION public.enqueue_alias_search();
