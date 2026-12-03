CREATE TRIGGER truncate_record_choice_cache
    AFTER TRUNCATE ON public.build_credits
    FOR EACH STATEMENT EXECUTE FUNCTION public.invalidate_record_choice_cache();
