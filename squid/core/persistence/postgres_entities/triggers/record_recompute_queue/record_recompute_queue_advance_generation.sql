CREATE TRIGGER record_recompute_queue_advance_generation
AFTER INSERT OR UPDATE OF enqueued_at ON public.record_recompute_queue
FOR EACH ROW EXECUTE FUNCTION public.advance_record_input_generation();
