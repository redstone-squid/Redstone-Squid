-- Queue the search documents of record titles: one at all-time and one at each
-- release an alias of the title's edition targets. The loader deletes the document
-- of a release that shares the all-time holders, or of a scope that never had holders.
CREATE FUNCTION public.enqueue_title_search(title_ids bigint[]) RETURNS void
    LANGUAGE sql
    AS $$
    SELECT public.upsert_search_projection_requests(
        'record',
        ARRAY(
            SELECT 'record:' || t.id::text
            FROM public.record_timeline_titles t
            WHERE t.id = ANY(title_ids)
            UNION
            SELECT 'record:' || t.id::text || '@' || a.version_id::text
            FROM public.record_timeline_titles t
            JOIN public.record_version_aliases a ON a.edition = t.edition AND a.version_id IS NOT NULL
            WHERE t.id = ANY(title_ids)
        ),
        'upsert'
    );
$$;
