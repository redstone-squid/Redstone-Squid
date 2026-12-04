CREATE TRIGGER truncate_record_choice_cache
    AFTER TRUNCATE ON public.record_timeline_current
    FOR EACH STATEMENT EXECUTE FUNCTION public.invalidate_record_choice_cache();
