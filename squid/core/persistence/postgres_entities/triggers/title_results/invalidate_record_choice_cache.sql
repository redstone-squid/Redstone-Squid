CREATE CONSTRAINT TRIGGER invalidate_record_choice_cache
    AFTER INSERT OR UPDATE OR DELETE ON public.title_results
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    EXECUTE FUNCTION public.invalidate_record_choice_cache();
