CREATE TRIGGER touch_record_listing_revision
    AFTER INSERT OR DELETE OR UPDATE OR TRUNCATE ON public.versions
    FOR EACH STATEMENT
    EXECUTE FUNCTION public.touch_record_listing_revision();
