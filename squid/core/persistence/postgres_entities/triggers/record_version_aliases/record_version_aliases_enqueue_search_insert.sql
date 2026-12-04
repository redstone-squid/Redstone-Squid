CREATE TRIGGER record_version_aliases_enqueue_search_insert
    AFTER INSERT ON public.record_version_aliases
    REFERENCING NEW TABLE AS new_rows
    FOR EACH STATEMENT
    EXECUTE FUNCTION public.enqueue_alias_search();
