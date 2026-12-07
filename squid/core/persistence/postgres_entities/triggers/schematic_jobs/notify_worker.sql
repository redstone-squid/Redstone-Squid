CREATE TRIGGER schematic_jobs_notify_worker
    AFTER INSERT ON public.schematic_jobs
    FOR EACH STATEMENT EXECUTE FUNCTION public.notify_worker_jobs();
