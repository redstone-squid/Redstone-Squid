CREATE FUNCTION public.minecraft_spec_excludes(spec text, v public.versions) RETURNS boolean
    LANGUAGE sql STABLE
    AS $_$
    SELECT CASE WHEN v.release_kind = 'beta' THEN EXISTS (
        SELECT FROM regexp_split_to_table(spec, ',') AS part
        CROSS JOIN LATERAL regexp_match(part,
            '^\s*(?:Java\s+)?!\s*(?:Java\s+)?(Beta\s+[0-9._]+)\s*(?:(\+)|[-~–—～]\s*(Beta\s+[0-9._]+))?\s*$', 'i') AS bounds
        JOIN public.versions lo ON lo.edition = v.edition AND lower(lo.label) = lower(bounds[1])
        LEFT JOIN public.versions hi ON hi.edition = v.edition AND lower(hi.label) = lower(bounds[3])
        WHERE v.sort_order >= lo.sort_order AND
            (bounds[2] IS NOT NULL OR v.sort_order <= CASE WHEN bounds[3] IS NULL THEN lo.sort_order ELSE hi.sort_order END)
    ) WHEN spec IS NULL OR v.edition <> CASE
        WHEN strpos(spec, 'Bedrock') > 0 THEN 'Bedrock' ELSE 'Java' END THEN false ELSE EXISTS (
        SELECT 1
        FROM regexp_split_to_table(translate(replace(replace(spec, 'Java', ''), 'Bedrock', ''), (chr(8211) || chr(8212) || '~' || chr(65374)), '----'), ',') AS part
        CROSS JOIN LATERAL regexp_match(
            part, '^\s*!\s*(\d{1,5}\.\d{1,5}(?:\.\d{1,5})?)\s*(?:(\+)|-\s*(\d{1,5}\.\d{1,5}(?:\.\d{1,5})?))?\s*$'
        ) AS matched
        CROSS JOIN LATERAL (
            SELECT string_to_array(matched[1], '.')::integer[] AS low,
                   string_to_array(matched[3], '.')::integer[] AS high,
                   string_to_array(v.label, '.')::integer[] AS release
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

