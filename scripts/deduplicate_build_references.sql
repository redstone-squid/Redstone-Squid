-- Preview by default. Pass -v execute=on to update one bounded batch.
\set ON_ERROR_STOP on
\if :{?execute}
\else
    \set execute off
\endif
\if :{?batch_size}
\else
    \set batch_size 100
\endif
\if :{?only_id}
\else
    \set only_id ''
\endif

\if :execute
    BEGIN;
    SELECT public.begin_build_edit(jsonb_build_object(
        'operation', 'edit',
        'source', 'deduplicate_build_references',
        'actor_system', 'data_migration',
        'operation_id', gen_random_uuid()
    ));
    \set write_cte ', updated AS (UPDATE public.builds AS b SET description = batch.remaining_description FROM batch WHERE b.id = batch.id AND b.revision = batch.revision AND b.description = batch.description AND b.lock_token IS NULL RETURNING b.id)'
    \set updated_count '(SELECT count(*) FROM updated)'
\else
    BEGIN READ ONLY;
    \set write_cte ''
    \set updated_count '0'
\endif
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

-- Only remove standalone HTTPS lines backed by an exact link the build views show.
WITH candidates AS (
    SELECT b.id, b.revision, b.description, b.lock_token, n.*
    FROM public.builds AS b
    CROSS JOIN LATERAL (
        SELECT count(*) FILTER (WHERE duplicate_link) AS duplicate_lines,
               nullif(string_agg(line, E'\n' ORDER BY position) FILTER (WHERE NOT duplicate_link), '')
                   AS remaining_description
        FROM (
            SELECT line, position, EXISTS (
                SELECT FROM public.build_links AS link
                WHERE link.build_id = b.id AND link.media_type IN ('image', 'video', 'world-download')
                  AND link.url = (regexp_match(line,
                      '^[[:blank:]]*References?:[[:blank:]]*(https://[^[:space:]<>]+)[[:space:]]*$', 'i'))[1]
                  AND link.url LIKE 'https://%'
            ) AS duplicate_link
            FROM string_to_table(b.description, E'\n') WITH ORDINALITY AS lines(line, position)
        ) AS matches
    ) AS n
    WHERE b.description ~* '(^|\n)[[:blank:]]*References?:'
      AND (nullif(:'only_id', '') IS NULL OR b.id = nullif(:'only_id', '')::bigint)
      AND n.duplicate_lines > 0
), batch AS (
    SELECT * FROM candidates WHERE lock_token IS NULL
    ORDER BY id LIMIT least(greatest(:'batch_size'::int, 1), 250)
)
:write_cte
SELECT (SELECT count(*) FROM candidates) AS matching_builds,
       (SELECT coalesce(sum(duplicate_lines), 0) FROM candidates) AS matching_lines,
       (SELECT count(*) FROM candidates WHERE lock_token IS NOT NULL) AS locked_builds,
       (SELECT count(*) FROM batch) AS selected,
       :updated_count AS updated,
       (SELECT string_agg(id::text, ',' ORDER BY id) FROM (SELECT id FROM batch ORDER BY id LIMIT 5) AS sample)
           AS sample_builds,
       (NOT :'execute'::boolean OR :updated_count = (SELECT count(*) FROM batch)) AS ready
\gset
\echo Matching builds :matching_builds Lines :matching_lines Locked :locked_builds Selected :selected Updated :updated
\if :{?sample_builds}
    \echo Sample builds :sample_builds
\endif

\if :ready
    \if :execute
        SELECT public.close_build_edit();
    \endif
    COMMIT;
\else
    ROLLBACK;
    DO $$ BEGIN RAISE EXCEPTION 'A selected build changed during the reference cleanup'; END $$;
\endif
