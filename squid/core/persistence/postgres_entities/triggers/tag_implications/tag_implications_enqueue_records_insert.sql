CREATE TRIGGER tag_implications_enqueue_records_insert
AFTER INSERT ON public.tag_implications
FOR EACH ROW
EXECUTE FUNCTION public.enqueue_record_tag_change();
