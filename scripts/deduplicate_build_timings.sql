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
        'source', 'deduplicate_build_timings',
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

-- Match one explicit duration in the same direction, without rounding away fractional ticks.
-- Leave parameterized doors and fenced descriptions for contextual review.
WITH lines AS (
    SELECT b.id, b.revision, b.description, b.lock_token, lines.line, lines.position,
           CASE lower(label[1])
               WHEN 'opening' THEN e.opening_time
               WHEN 'closing' THEN e.closing_time
           END AS ticks,
           CASE lower(label[1])
               WHEN 'opening' THEN e.opening_time_approximate
               WHEN 'closing' THEN e.closing_time_approximate
           END AS approximate,
           count(*) OVER (PARTITION BY b.id, lower(label[1])) AS lines_with_label
    FROM public.builds AS b
    JOIN public.entrances AS e ON e.build_id = b.id
    LEFT JOIN public.doors AS d ON d.build_id = b.id
    CROSS JOIN LATERAL string_to_table(b.description, E'\n') WITH ORDINALITY AS lines(line, position)
    CROSS JOIN LATERAL (SELECT regexp_match(line, '^[[:blank:]]*(opening|closing):', 'i') AS label) AS labels
    WHERE b.submission_status = 1 AND d.parameterization IS NULL
      AND b.description ~* '(^|\n)(opening|closing):'
      AND b.description !~ '(^|\n)[[:blank:]]*(```|~~~)'
      AND (nullif(:'only_id', '') IS NULL OR b.id = nullif(:'only_id', '')::bigint)
), parsed AS (
    SELECT lines.*, regexp_match(line,
        '^(?:opening|closing):[[:blank:]]*([~≈])?[[:blank:]]*'
        '([0-9]{1,12}(?:\.[0-9]{1,12})?|\.[0-9]{1,12})[[:blank:]]*-?[[:blank:]]*'
        '(s|secs?|seconds?|gt|game[ -]?ticks?|rt|redstone[ -]?ticks?)[[:space:]]*$',
        'i') AS duration
    FROM lines
), classified AS (
    SELECT parsed.*, coalesce(
        lines_with_label = 1
        AND approximate = (duration[1] IS NOT NULL)
        AND ticks = duration[2]::numeric * CASE left(lower(duration[3]), 1)
            WHEN 's' THEN 20
            WHEN 'g' THEN 1
            WHEN 'r' THEN 2
        END,
        false
    ) AS duplicate
    FROM parsed
), candidates AS (
    SELECT id, revision, description, lock_token,
           array_agg(line ORDER BY position) FILTER (WHERE duplicate) AS removed_lines,
           string_agg(line, E'\n' ORDER BY position) FILTER (WHERE NOT duplicate) AS remaining
    FROM classified
    GROUP BY id, revision, description, lock_token
    HAVING bool_or(duplicate)
), batch AS (
    SELECT id, revision, description, removed_lines,
           CASE WHEN remaining !~ '^[[:space:]]*$' THEN remaining END AS remaining_description
    FROM candidates WHERE lock_token IS NULL
    ORDER BY id LIMIT least(greatest(:'batch_size'::int, 1), 250)
)
:write_cte
SELECT (SELECT count(*) FROM candidates) AS matching_builds,
       (SELECT coalesce(sum(cardinality(removed_lines)), 0) FROM candidates) AS matching_lines,
       (SELECT count(*) FROM candidates WHERE lock_token IS NOT NULL) AS locked_builds,
       (SELECT count(*) FROM batch) AS selected,
       :updated_count AS updated,
       (SELECT coalesce(jsonb_agg(jsonb_build_object('id', id, 'lines', removed_lines) ORDER BY id), '[]')
        FROM batch) AS removed_lines,
       (NOT :'execute'::boolean OR :updated_count = (SELECT count(*) FROM batch)) AS ready
\gset
\echo Matching builds :matching_builds Lines :matching_lines Locked :locked_builds Selected :selected Updated :updated
\echo :removed_lines

\if :ready
    \if :execute
        SELECT public.close_build_edit();
    \endif
    COMMIT;
\else
    ROLLBACK;
    DO $$ BEGIN RAISE EXCEPTION 'A selected build changed during the timing cleanup'; END $$;
\endif
