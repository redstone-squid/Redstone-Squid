CREATE TRIGGER credited_names_enqueue_search
    AFTER INSERT OR DELETE OR UPDATE ON public.credited_names
    FOR EACH ROW
    EXECUTE FUNCTION public.enqueue_metadata_search_projection();
