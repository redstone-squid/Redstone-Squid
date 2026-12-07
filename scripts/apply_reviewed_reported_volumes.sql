-- Supply plan_base64 as base64-encoded JSON. Each row has id, revision, volume,
-- approximate, old_description, and description (the replacement or null).
-- Preview by default. Pass -v execute=on to write the entire reviewed plan.
\set ON_ERROR_STOP on
\if :{?execute}
\else
    \set execute off
\endif

\if :execute
    BEGIN;
    SELECT public.begin_build_edit(jsonb_build_object(
        'operation', 'edit',
        'source', 'reported_volume_manual_backfill',
        'actor_system', 'data_migration',
        'operation_id', gen_random_uuid()
    ));
    \set write_cte ', updated AS (UPDATE public.builds AS b SET reported_volume = e.volume, reported_volume_approximate = e.approximate, description = e.description FROM eligible AS e WHERE (SELECT ready FROM validation) AND b.id = e.id AND b.revision = e.revision AND b.description = e.old_description AND b.reported_volume IS NULL RETURNING b.id)'
    \set updated_count '(SELECT count(*) FROM updated)'
\else
    BEGIN READ ONLY;
    \set write_cte ''
    \set updated_count '0'
\endif
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

WITH plan AS (
    SELECT *
    FROM jsonb_to_recordset(convert_from(decode(:'plan_base64', 'base64'), 'UTF8')::jsonb)
        AS reviewed(id bigint, revision bigint, volume bigint, approximate boolean, old_description text, description text)
), eligible AS (
    SELECT p.*
    FROM plan AS p
    JOIN public.builds AS b USING (id)
    WHERE b.revision = p.revision AND b.description = p.old_description AND b.reported_volume IS NULL
      AND p.volume BETWEEN 1 AND 9007199254740991 AND p.approximate IS NOT NULL
      AND p.old_description ~* '(^|\n)[[:blank:]]*Reported volume:'
      AND coalesce(p.description, '') !~* '(^|\n)[[:blank:]]*Reported volume:'
), validation AS (
    SELECT count(*) AS planned, count(DISTINCT id) AS unique_builds,
           count(*) > 0 AND count(*) = count(DISTINCT id) AND count(*) = (SELECT count(*) FROM eligible) AS ready
    FROM plan
)
:write_cte
SELECT planned, unique_builds, (SELECT count(*) FROM eligible) AS eligible, :updated_count AS updated,
       ready AND (NOT :'execute'::boolean OR planned = :updated_count) AS ready
FROM validation
\gset
\echo Planned :planned Unique :unique_builds Eligible :eligible Updated :updated

\if :ready
    \if :execute
        SELECT public.close_build_edit();
    \endif
    COMMIT;
\else
    ROLLBACK;
    DO $$ BEGIN RAISE EXCEPTION 'Reviewed volume plan is empty, invalid, or stale'; END $$;
\endif
