-- Run after the worker upgrade so the previous projector cannot consume these requests.
\set ON_ERROR_STOP on
\if :{?execute}
\else
    \set execute off
\endif

WITH resets (build_id, field_name, ticks) AS (
    SELECT build_id, 'opening_reset_time', opening_reset_time FROM public.entrances
    UNION ALL SELECT build_id, 'closing_reset_time', closing_reset_time FROM public.entrances
    UNION ALL SELECT build_id, 'extension_reset_time', extension_reset_time FROM public.extenders
    UNION ALL SELECT build_id, 'retraction_reset_time', retraction_reset_time FROM public.extenders
), missing AS (
    SELECT DISTINCT d.source_key
    FROM resets r
    JOIN public.search_documents d ON d.resource_kind = 'build' AND d.source_key = r.build_id::text
    WHERE r.ticks IS NOT NULL
      AND NOT EXISTS (
          SELECT FROM public.search_values v WHERE v.document_id = d.id AND v.field_name = r.field_name
      )
      AND NOT EXISTS (
          SELECT FROM public.search_projection_queue q WHERE q.resource_kind = 'build' AND q.source_key = d.source_key
      )
)
\if :execute
    INSERT INTO public.search_projection_queue (resource_kind, source_key)
    SELECT 'build', source_key FROM missing ORDER BY source_key
    ON CONFLICT (resource_kind, source_key) DO NOTHING;
\else
    SELECT count(*) AS builds_to_queue FROM missing;
\endif
