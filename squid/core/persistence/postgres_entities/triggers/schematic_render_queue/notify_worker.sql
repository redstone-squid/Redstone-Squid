CREATE TRIGGER schematic_render_queue_notify_worker
    AFTER INSERT ON public.schematic_render_queue
    FOR EACH STATEMENT EXECUTE FUNCTION public.notify_worker_jobs();
