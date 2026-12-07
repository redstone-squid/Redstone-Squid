CREATE TRIGGER media_normalization_jobs_notify_worker
    AFTER INSERT ON public.media_normalization_jobs
    FOR EACH STATEMENT EXECUTE FUNCTION public.notify_worker_jobs();
