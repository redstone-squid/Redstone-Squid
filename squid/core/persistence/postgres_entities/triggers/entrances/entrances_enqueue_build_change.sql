CREATE TRIGGER entrances_enqueue_build_change
    AFTER INSERT OR DELETE OR UPDATE ON public.entrances
    FOR EACH ROW
    EXECUTE FUNCTION public.enqueue_build_change();
