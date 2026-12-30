-- Records show their holders' build titles and credits, and match the names of their
-- categories' tags. When those documents change, queue the records that read them.
-- The store skips unchanged documents, so an edit that changes nothing a record reads
-- still queues its records, but their documents are then left alone.
CREATE FUNCTION public.enqueue_dependent_record_search() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    kinds text[];
    keys text[];
BEGIN
    IF TG_OP = 'INSERT' THEN
        SELECT array_agg(resource_kind), array_agg(source_key) INTO kinds, keys FROM new_rows;
    ELSIF TG_OP = 'DELETE' THEN
        SELECT array_agg(resource_kind), array_agg(source_key) INTO kinds, keys FROM old_rows;
    ELSIF TG_TABLE_NAME = 'search_documents' THEN
        SELECT array_agg(n.resource_kind), array_agg(n.source_key) INTO kinds, keys
        FROM new_rows n JOIN old_rows o ON o.id = n.id
        WHERE n.status IS DISTINCT FROM o.status;
    ELSE
        SELECT array_agg(d.resource_kind), array_agg(d.source_key) INTO kinds, keys
        FROM new_rows n JOIN old_rows o ON o.document_id = n.document_id
        JOIN public.search_documents d ON d.id = n.document_id
        WHERE (n.title, n.document_data) IS DISTINCT FROM (o.title, o.document_data);
    END IF;
    IF kinds IS NULL THEN
        RETURN NULL;
    END IF;
    -- CASE keeps the casts away from keys of other kinds.
    PERFORM public.enqueue_record_search(
        ARRAY(
            SELECT DISTINCT c.record_id
            FROM unnest(kinds, keys) AS changed(kind, key)
            JOIN public.record_timeline_outcome_builds b
                ON b.build_id = CASE WHEN changed.kind = 'build' AND changed.key ~ '^[0-9]+$' THEN changed.key::bigint END
                AND NOT b.tied
            JOIN public.record_timeline_current c ON c.outcome_id = b.outcome_id
        )
    );
    PERFORM public.upsert_search_projection_requests(
        'record',
        ARRAY(
            SELECT d.source_key
            FROM unnest(kinds, keys) AS changed(kind, key)
            JOIN public.search_values v
                ON v.field_name = 'category_tag_id'
                AND v.numeric_value = CASE
                    WHEN changed.kind = 'metadata' AND changed.key ~ '^tag:[0-9]+$'
                    THEN split_part(changed.key, ':', 2)::numeric
                END
            JOIN public.search_documents d ON d.id = v.document_id AND d.resource_kind = 'record'
        ),
        'upsert'
    );
    RETURN NULL;
END;
$$;
