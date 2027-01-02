CREATE TRIGGER creator_handles_enqueue_credited_builds
    AFTER INSERT OR DELETE OR UPDATE OF creator_id, platform, stable_id, is_public ON public.creator_handles
    FOR EACH ROW
    EXECUTE FUNCTION public.enqueue_handle_credited_builds();
