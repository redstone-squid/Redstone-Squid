CREATE FUNCTION public.enqueue_record_tag_change() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    INSERT INTO public.record_recompute_queue (scope_key, build_kind, reasons)
    SELECT build_kind, build_kind, '["tag_change"]'::jsonb
    FROM public.record_input_generations ORDER BY build_kind
    ON CONFLICT (scope_key) DO UPDATE SET
        enqueued_at = now(), available_at = now(),
        claimed_at = NULL, claim_token = NULL;
    RETURN NULL;
END;
$$;

