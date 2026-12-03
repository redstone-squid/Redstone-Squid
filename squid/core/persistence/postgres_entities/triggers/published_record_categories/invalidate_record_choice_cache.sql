CREATE CONSTRAINT TRIGGER invalidate_record_choice_cache
    AFTER INSERT OR UPDATE OR DELETE ON public.published_record_categories
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    EXECUTE FUNCTION public.invalidate_record_choice_cache();
