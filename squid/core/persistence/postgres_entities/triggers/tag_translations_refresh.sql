CREATE TRIGGER tag_translations_refresh
AFTER INSERT OR UPDATE OR DELETE ON public.tag_translations
FOR EACH ROW EXECUTE FUNCTION public.refresh_tag_translation();
