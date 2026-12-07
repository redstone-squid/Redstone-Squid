CREATE FUNCTION public.notify_worker_jobs() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    -- Same contract as squid_domain_events: NOTIFY arrives only after commit and
    -- is a latency hint. Workers still poll their queues as the durable signal.
    -- Only inserts notify: claims are updates, so notifying on them would wake
    -- the worker into another claim, forever.
    PERFORM pg_notify('squid_worker_jobs', TG_TABLE_NAME);
    RETURN NULL;
END;
$$;

