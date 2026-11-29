CREATE FUNCTION public.minecraft_spec_excludes(spec text, edition text, release integer[]) RETURNS boolean
    LANGUAGE sql IMMUTABLE
    AS $_$
    SELECT CASE WHEN spec IS NULL OR edition <> CASE
        WHEN strpos(spec, 'Bedrock') > 0 THEN 'Bedrock' ELSE 'Java' END THEN false ELSE EXISTS (
        SELECT 1
        FROM regexp_split_to_table(translate(replace(replace(spec, 'Java', ''), 'Bedrock', ''), (chr(8211) || chr(8212) || '~' || chr(65374)), '----'), ',') AS part
        CROSS JOIN LATERAL regexp_match(
            part, '^\s*!\s*(\d{1,5}\.\d{1,5}(?:\.\d{1,5})?)\s*(?:(\+)|-\s*(\d{1,5}\.\d{1,5}(?:\.\d{1,5})?))?\s*$'
        ) AS matched
        CROSS JOIN LATERAL (
            SELECT string_to_array(matched[1], '.')::integer[] AS low,
                   string_to_array(matched[3], '.')::integer[] AS high
        ) AS bounds
        WHERE CASE
            WHEN matched[2] IS NOT NULL THEN release >= low
            WHEN high IS NOT NULL THEN release >= low AND release <= CASE
                WHEN cardinality(high) = 2 THEN high || 32767 ELSE high END
            WHEN cardinality(low) = 2 THEN release[1:2] = low
            ELSE release = low
        END
    ) END;
    $_$;

