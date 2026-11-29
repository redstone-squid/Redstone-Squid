CREATE TRIGGER build_versions_compatibility_refresh
    AFTER INSERT OR DELETE OR UPDATE ON public.build_versions
    FOR EACH ROW
    EXECUTE FUNCTION public.refresh_compatibility_after_version_claim();
