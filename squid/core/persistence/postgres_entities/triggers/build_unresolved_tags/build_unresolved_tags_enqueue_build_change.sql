CREATE TRIGGER build_unresolved_tags_enqueue_build_change
    AFTER INSERT OR DELETE OR UPDATE ON public.build_unresolved_tags
    FOR EACH ROW
    EXECUTE FUNCTION public.enqueue_build_change();
