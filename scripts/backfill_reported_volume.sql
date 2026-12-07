-- Preview by default. Pass -v execute=on to migrate one batch.
-- Repeat until no eligible builds remain. Use -v batch_size=1 for a canary.
\set ON_ERROR_STOP on
\if :{?execute}
\else
    \set execute off
\endif
\if :{?batch_size}
\else
    \set batch_size 250
\endif

\if :execute
    BEGIN;
    SELECT public.begin_build_edit(jsonb_build_object(
        'operation', 'edit',
        'source', 'reported_volume_backfill',
        'actor_system', 'data_migration',
        'operation_id', gen_random_uuid()
    ));
    \set write_cte ', updated AS (UPDATE public.builds AS b SET reported_volume = batch.volume, reported_volume_approximate = batch.approximate, description = batch.remaining_description FROM batch WHERE b.id = batch.id AND b.description = batch.description AND b.reported_volume IS NULL RETURNING b.id)'
    \set updated_count '(SELECT count(*) FROM updated)'
\else
    BEGIN READ ONLY;
    \set write_cte ''
    \set updated_count '0'
\endif
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

-- A line can carry one enclosing volume. Preserve conflicting lines and prose.
WITH notes AS (
    SELECT b.id, b.description, b.reported_volume, n.*
    FROM public.builds AS b
    CROSS JOIN LATERAL (
        SELECT count(*) FILTER (WHERE is_volume_note) AS note_count,
               max(line) FILTER (WHERE is_volume_note) AS volume_note,
               nullif(string_agg(line, E'\n' ORDER BY position) FILTER (WHERE NOT is_volume_note), '')
                   AS remaining_description
        FROM (
            SELECT line, position, line ~* '^[[:blank:]]*Reported volume:' AS is_volume_note
            FROM string_to_table(b.description, E'\n') WITH ORDINALITY AS lines(line, position)
        ) AS lines
    ) AS n
    WHERE b.description ~* '(^|\n)[[:blank:]]*Reported volume:'
), parsed AS (
    SELECT notes.*,
           regexp_match(
               volume_note,
               '^[[:blank:]]*Reported volume:[[:blank:]]*'
               '(?:([~≈]|(?:about|around|roughly|approx(?:imately)?)\y\.?)[[:blank:]]*)?'
               || U&'([0-9]{1,16}|[0-9]{1,3}(?:,[0-9]{3}){1,5}|[0-9]{1,3}(?:[ \00A0\2009\202F][0-9]{3}){1,5})(ish)?'
               || '(?:[[:blank:]]*(?:(?:cubic[[:blank:]]+)?blocks?|b[³3]?|blocks?[³3]|blocks?[[:blank:]]+volume))?'
               '[[:space:]]*$',
               'i'
           ) AS parts
    FROM notes
    WHERE note_count = 1 AND reported_volume IS NULL
), claims AS (
    SELECT parsed.*,
           translate(parts[2], U&', \00A0\2009\202F', '')::bigint AS volume,
           parts[1] IS NOT NULL OR parts[3] IS NOT NULL AS approximate
    FROM parsed
), eligible AS (
    SELECT * FROM claims WHERE volume BETWEEN 1 AND 9007199254740991
), batch AS (
    SELECT * FROM eligible ORDER BY id LIMIT least(greatest(:'batch_size'::int, 1), 1000)
)
:write_cte
SELECT jsonb_build_object(
    'builds_with_notes', (SELECT count(*) FROM notes),
    'already_structured', (SELECT count(*) FROM notes WHERE reported_volume IS NOT NULL),
    'ambiguous', (SELECT count(*) FROM notes WHERE reported_volume IS NULL AND note_count > 1),
    'unparsed', (SELECT count(*) FROM claims WHERE volume IS NULL OR volume NOT BETWEEN 1 AND 9007199254740991),
    'eligible', (SELECT count(*) FROM eligible),
    'approximate', (SELECT count(*) FROM eligible WHERE approximate),
    'selected', (SELECT count(*) FROM batch),
    'updated', :updated_count,
    'sample', (SELECT coalesce(jsonb_agg(jsonb_build_array(id, volume, approximate) ORDER BY id), '[]') FROM (
        SELECT id, volume, approximate FROM batch ORDER BY id LIMIT 5
    ) AS sample)
);

\if :execute
    SELECT public.close_build_edit();
\endif
COMMIT;
