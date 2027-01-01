CREATE TRIGGER build_catalogue_entries_enqueue_build_change
    AFTER INSERT OR DELETE OR UPDATE ON public.build_catalogue_entries
    FOR EACH ROW
    EXECUTE FUNCTION public.enqueue_build_change();
