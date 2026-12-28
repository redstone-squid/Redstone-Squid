-- Search indexes titles at the releases aliases target, in the all-time document where the
-- holders are the same. When an alias moves, queue every title of its edition at all-time and
-- at the old and the new release.
CREATE FUNCTION public.enqueue_alias_search() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    editions text[];
    versions smallint[];
BEGIN
    IF TG_OP = 'INSERT' THEN
        SELECT array_agg(edition), array_agg(version_id) INTO editions, versions FROM new_rows;
    ELSIF TG_OP = 'DELETE' THEN
        SELECT array_agg(edition), array_agg(version_id) INTO editions, versions FROM old_rows;
    ELSE
        SELECT array_agg(moved.edition), array_agg(moved.version_id) INTO editions, versions
        FROM new_rows n
        JOIN old_rows o ON (o.edition, o.name) = (n.edition, n.name)
        CROSS JOIN LATERAL (VALUES (n.edition, n.version_id), (o.edition, o.version_id)) AS moved(edition, version_id)
        WHERE n.version_id IS DISTINCT FROM o.version_id;
    END IF;
    IF editions IS NULL THEN
        RETURN NULL;
    END IF;
    PERFORM public.upsert_search_projection_requests(
        'record',
        ARRAY(
            SELECT 'record:' || t.id::text || '@' || target.version_id::text
            FROM unnest(editions, versions) AS target(edition, version_id)
            JOIN public.record_timeline_titles t ON t.edition = target.edition
            WHERE target.version_id IS NOT NULL
            UNION
            SELECT 'record:' || t.id::text
            FROM public.record_timeline_titles t
            WHERE t.edition = ANY(editions)
        ),
        'upsert'
    );
    RETURN NULL;
END;
$$;
