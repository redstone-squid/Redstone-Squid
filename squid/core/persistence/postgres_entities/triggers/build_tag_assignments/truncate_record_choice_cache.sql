CREATE TRIGGER truncate_record_choice_cache
    AFTER TRUNCATE ON public.build_tag_assignments
    FOR EACH STATEMENT EXECUTE FUNCTION public.invalidate_record_choice_cache();
