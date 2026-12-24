CREATE TRIGGER tag_definitions_enqueue_records_delete
AFTER DELETE ON public.tag_definitions
FOR EACH ROW
WHEN (
    OLD.authority = 'official' AND OLD.semantic_kind <> 'showcase'
)
EXECUTE FUNCTION public.enqueue_record_tag_change();
