CREATE TRIGGER truncate_record_choice_cache
    AFTER TRUNCATE ON public.published_record_categories
    FOR EACH STATEMENT EXECUTE FUNCTION public.invalidate_record_choice_cache();
