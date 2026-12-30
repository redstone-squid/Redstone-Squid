-- Queue the search documents of records: one at all-time and one at each
-- release an alias of the record's edition targets. The loader deletes the document
-- of a release that shares the all-time holders, or of a scope that never had holders.
CREATE FUNCTION public.enqueue_record_search(record_ids bigint[]) RETURNS void
    LANGUAGE sql
    AS $$
    SELECT public.upsert_search_projection_requests(
        'record',
        ARRAY(
            SELECT 'record:' || t.id::text
            FROM public.records t
            WHERE t.id = ANY(record_ids)
            UNION
            SELECT 'record:' || t.id::text || '@' || a.version_id::text
            FROM public.records t
            JOIN public.record_version_aliases a ON a.edition = t.edition AND a.version_id IS NOT NULL
            WHERE t.id = ANY(record_ids)
        ),
        'upsert'
    );
$$;
