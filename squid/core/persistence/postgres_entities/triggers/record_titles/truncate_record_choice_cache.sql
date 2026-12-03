CREATE TRIGGER truncate_record_choice_cache
    AFTER TRUNCATE ON public.record_titles
    FOR EACH STATEMENT EXECUTE FUNCTION public.invalidate_record_choice_cache();
