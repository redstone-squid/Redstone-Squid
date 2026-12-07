-- Produces a JSON plan for apply_reviewed_build_references.sql.
-- Delete the original-post duplicate and keep URLs for other retained messages.
BEGIN READ ONLY;
SET LOCAL statement_timeout = '15s';

WITH candidates AS (
    SELECT id, revision, description
    FROM public.builds
    WHERE submission_status = 1 AND lock_token IS NULL
      AND description ~* '(^|\n)[[:blank:]]*Source:'
), sources AS (
    SELECT s.build_id, m.content,
           CASE WHEN m.guild_id IS NOT NULL AND m.channel_id IS NOT NULL
               THEN format('https://discord.com/channels/%s/%s/%s', m.guild_id, m.channel_id, m.id)
           END AS url,
           s.position
    FROM candidates b
    JOIN public.build_source_messages s ON s.build_id = b.id
    JOIN public.messages m ON m.id = s.message_id
), classified AS (
    SELECT b.id, lines.position, lines.line,
           CASE WHEN EXISTS (
               SELECT FROM sources s
               WHERE s.build_id = b.id AND strpos(s.content, btrim(lines.line, E' \t\r')) > 0
           ) THEN NULL
           ELSE (
               SELECT s.url
               FROM sources s
               WHERE s.build_id = b.id AND s.url = matched.url
           ) END AS generated_source_url,
           (
               SELECT CASE WHEN count(*) = 1 THEN min(s.url) END
               FROM sources s
               WHERE s.build_id = b.id AND s.url IS NOT NULL
                 AND s.position = (SELECT min(first.position) FROM sources first
                                   WHERE first.build_id = b.id AND first.url IS NOT NULL)
           ) AS original_url
    FROM candidates b
    CROSS JOIN LATERAL string_to_table(b.description, E'\n') WITH ORDINALITY AS lines(line, position)
    CROSS JOIN LATERAL (
        SELECT (regexp_match(lines.line,
            '^[[:blank:]]*Source:[[:blank:]]*(https://discord\.com/channels/[0-9]+/[0-9]+/[0-9]+)[[:space:]]*$', 'i'))[1]
            AS url
    ) AS matched
), cleaned AS (
    SELECT id, string_agg(
        CASE WHEN generated_source_url = original_url THEN NULL
             ELSE coalesce(generated_source_url, line)
        END, E'\n' ORDER BY position
    ) AS description
    FROM classified
    GROUP BY id
    HAVING bool_or(generated_source_url IS NOT NULL)
), plan AS (
    SELECT b.id, b.revision, b.description AS old_description,
           CASE WHEN c.description ~ '^[[:space:]]*$' THEN NULL ELSE c.description END AS description,
           ARRAY[]::text[] AS links
    FROM candidates b JOIN cleaned c USING (id)
)
SELECT coalesce(jsonb_agg(plan ORDER BY id), '[]'::jsonb) FROM plan;
ROLLBACK;
