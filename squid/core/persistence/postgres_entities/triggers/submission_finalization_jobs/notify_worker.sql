CREATE TRIGGER submission_finalization_jobs_notify_worker
    AFTER INSERT ON public.submission_finalization_jobs
    FOR EACH STATEMENT EXECUTE FUNCTION public.notify_worker_jobs();
