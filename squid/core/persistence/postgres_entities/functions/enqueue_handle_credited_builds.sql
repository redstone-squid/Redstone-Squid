-- Queue the builds credited to an identity or handle whose creator or visibility changed.
-- Build documents index the public IDs of the creators their credits publicly belong to.
CREATE FUNCTION public.enqueue_handle_credited_builds() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    old_row jsonb := to_jsonb(OLD);
    new_row jsonb := to_jsonb(NEW);
BEGIN
    PERFORM public.upsert_search_projection_request('build', credited.build_id::text, 'upsert')
    FROM (
        SELECT DISTINCT bc.build_id
        FROM public.build_credits bc
        JOIN (
            SELECT COALESCE(changed->>'provider', changed->>'platform') AS platform,
                COALESCE(changed->>'subject', changed->>'stable_id') AS stable_id
            FROM (VALUES (old_row), (new_row)) AS rows(changed)
        ) AS known ON bc.subject = known.stable_id AND bc.kind = known.platform
        ORDER BY bc.build_id
    ) AS credited;
    RETURN NULL;
END;
$$;
