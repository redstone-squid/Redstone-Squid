CREATE TRIGGER tag_definitions_enqueue_records_update
AFTER UPDATE ON public.tag_definitions
FOR EACH ROW
WHEN (
    (OLD.authority = 'official' AND OLD.semantic_kind <> 'showcase')
    OR (NEW.authority = 'official' AND NEW.semantic_kind <> 'showcase')
)
EXECUTE FUNCTION public.enqueue_record_tag_change();
