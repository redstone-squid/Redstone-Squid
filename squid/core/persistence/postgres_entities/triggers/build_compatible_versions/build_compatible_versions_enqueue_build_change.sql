CREATE TRIGGER build_compatible_versions_enqueue_build_change
    AFTER INSERT OR DELETE OR UPDATE ON public.build_compatible_versions
    FOR EACH ROW
    EXECUTE FUNCTION public.enqueue_build_change();
