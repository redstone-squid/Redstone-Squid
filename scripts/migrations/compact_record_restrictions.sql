-- Run with psql after the shared restriction reader and writer have rolled out.
-- Each batch commits separately. Repeating an interrupted run is safe.
\set ON_ERROR_STOP on
DO $$
DECLARE
    after_id bigint := 0;
    last_id bigint;
    removed bigint;
    total bigint := 0;
BEGIN
    LOOP
        SET LOCAL lock_timeout = '2s';
        WITH batch AS MATERIALIZED (
            SELECT id FROM search_documents
            WHERE resource_kind = 'record' AND id > after_id
            ORDER BY id LIMIT 500 FOR UPDATE
        ), names AS MATERIALIZED (
            SELECT (c.document_data->>'tag_id')::numeric AS tag_id, v.text_value
            FROM search_documents d JOIN search_document_contents c ON c.document_id = d.id
            JOIN search_values v ON v.document_id = d.id
            WHERE d.resource_kind = 'metadata' AND c.document_data->>'authority' = 'official'
              AND c.document_data->>'semantic_kind' = 'restriction' AND v.field_name = 'restriction'
        ), shared AS (
            SELECT b.id, array_agg(DISTINCT n.text_value ORDER BY n.text_value) AS spellings
            FROM batch b JOIN search_values v ON v.document_id = b.id AND v.field_name = 'category_tag_id'
            JOIN names n ON n.tag_id = v.numeric_value
            GROUP BY b.id
        ), stored AS (
            SELECT b.id, array_agg(DISTINCT v.text_value ORDER BY v.text_value) AS spellings
            FROM batch b JOIN search_values v ON v.document_id = b.id AND v.field_name = 'restriction'
            GROUP BY b.id
        ), discarded AS (
            DELETE FROM search_values v
            USING stored JOIN shared USING (id, spellings)
            WHERE v.document_id = stored.id AND v.field_name = 'restriction'
            RETURNING 1
        )
        SELECT (SELECT max(id) FROM batch), count(*) INTO last_id, removed FROM discarded;
        EXIT WHEN last_id IS NULL;
        after_id := last_id;
        total := total + removed;
        COMMIT;
    END LOOP;
    RAISE NOTICE 'Removed % redundant record restriction rows', total;
END;
$$;
