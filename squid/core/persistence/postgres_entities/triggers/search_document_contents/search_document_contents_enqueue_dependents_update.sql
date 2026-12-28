CREATE TRIGGER search_document_contents_enqueue_dependents_update
    AFTER UPDATE ON public.search_document_contents
    REFERENCING OLD TABLE AS old_rows NEW TABLE AS new_rows
    FOR EACH STATEMENT
    EXECUTE FUNCTION public.enqueue_dependent_record_search();
