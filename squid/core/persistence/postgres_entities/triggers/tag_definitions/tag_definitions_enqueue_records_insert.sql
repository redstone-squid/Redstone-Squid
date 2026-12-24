-- Records compare official restrictions and patterns only, so other tags leave them as they are.
CREATE TRIGGER tag_definitions_enqueue_records_insert
AFTER INSERT ON public.tag_definitions
FOR EACH ROW
WHEN (
    NEW.authority = 'official' AND NEW.semantic_kind <> 'showcase'
)
EXECUTE FUNCTION public.enqueue_record_tag_change();
