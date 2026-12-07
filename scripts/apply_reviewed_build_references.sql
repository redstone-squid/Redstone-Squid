-- plan_base64 encodes a JSON array with id, revision, old_description,
-- description, and links (HTTPS URLs to stage without a media type).
-- Preview by default. Pass -v execute=on to apply the entire reviewed batch.
\set ON_ERROR_STOP on
\if :{?execute}
\else
    \set execute off
\endif

\if :execute
    BEGIN;
    SELECT public.begin_build_edit(jsonb_build_object(
        'operation', 'edit',
        'source', 'reviewed_build_references',
        'actor_system', 'data_migration',
        'operation_id', gen_random_uuid()
    ));
    \set lock_builds 'FOR UPDATE OF b'
    \set write_cte ', added AS (INSERT INTO public.build_links (build_id, url) SELECT id, url FROM links WHERE (SELECT ready FROM validation) RETURNING build_id), updated AS (UPDATE public.builds AS b SET description = e.description FROM eligible AS e WHERE (SELECT ready FROM validation) AND b.id = e.id AND b.description IS DISTINCT FROM e.description RETURNING b.id)'
    \set added_count '(SELECT count(*) FROM added)'
    \set updated_count '(SELECT count(*) FROM updated)'
\else
    BEGIN READ ONLY;
    \set lock_builds ''
    \set write_cte ''
    \set added_count '0'
    \set updated_count '0'
\endif
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

WITH plan AS (
    SELECT *
    FROM jsonb_to_recordset(convert_from(decode(:'plan_base64', 'base64'), 'UTF8')::jsonb)
        AS reviewed(id bigint, revision bigint, old_description text, description text, links text[])
), eligible AS MATERIALIZED (
    SELECT p.*
    FROM plan AS p
    JOIN public.builds AS b USING (id)
    WHERE b.revision = p.revision AND b.description = p.old_description AND b.lock_token IS NULL
      AND b.submission_status = 1 AND p.links IS NOT NULL
      AND (p.description IS DISTINCT FROM p.old_description OR cardinality(p.links) > 0)
    ORDER BY b.id
    :lock_builds
), links AS (
    SELECT e.id, u.url
    FROM eligible AS e CROSS JOIN LATERAL unnest(e.links) AS u(url)
    WHERE u.url ~ '^https://[^[:space:]<>]+$'
      AND position(u.url in e.old_description) > 0 AND position(u.url in e.description) > 0
      AND NOT EXISTS (SELECT FROM public.build_links l WHERE l.build_id = e.id AND l.url = u.url)
), validation AS (
    SELECT count(*) AS planned,
           count(*) > 0
           AND count(*) = count(DISTINCT id)
           AND count(*) = (SELECT count(*) FROM eligible)
           AND (SELECT count(*) FROM links) = coalesce(sum(cardinality(plan.links)), 0)
           AND (SELECT count(*) FROM links) = (SELECT count(DISTINCT (id, url)) FROM links) AS ready
    FROM plan
)
:write_cte
SELECT planned, (SELECT count(*) FROM eligible) AS eligible,
       (SELECT count(*) FROM links) AS links_to_stage, :added_count AS links_staged,
       :updated_count AS descriptions_updated,
       ready AND (NOT :'execute'::boolean OR (
           :added_count = (SELECT count(*) FROM links)
           AND :updated_count = (SELECT count(*) FROM eligible WHERE description IS DISTINCT FROM old_description)
       )) AS ready
FROM validation
\gset
\echo Planned :planned Eligible :eligible Links to stage :links_to_stage Staged :links_staged Descriptions updated :descriptions_updated

\if :ready
    \if :execute
        SELECT public.close_build_edit();
    \endif
    COMMIT;
\else
    ROLLBACK;
    DO $$ BEGIN RAISE EXCEPTION 'Reviewed reference plan is empty, invalid, or stale'; END $$;
\endif
