-- Counts doors by the form they will become; see docs/plans/door-model.md. Changes nothing.
-- psql "$SQUID_DATABASE_URL" --csv -f scripts/audit_door_forms.sql
-- Withdrawn and rejected doors are included, because the migration converts them too.
BEGIN READ ONLY;
SET LOCAL statement_timeout = '30s';

WITH tagged AS (
    SELECT a.build_id,
           count(*) FILTER (WHERE t.semantic_kind = 'restriction') AS restrictions,
           bool_or(t.stable_key IN ('expandable', 'finitely_expandable', 'infinitely_expandable')) AS expandable,
           bool_or(t.stable_key IN ('tileable', 'full_tileable', 'semi_tileable')) AS tileable
    FROM public.build_tag_assignments a
    JOIN public.tag_definitions t ON t.id = a.tag_id
    GROUP BY a.build_id
), described AS (
    SELECT b.id, b.submission_status, d.parameterization,
           coalesce(t.restrictions, 0) AS restrictions,
           coalesce(t.expandable, false) AS expandable,
           coalesce(t.tileable, false) AS tileable,
           e.door_width IS NOT NULL AND e.door_height IS NOT NULL AS opening,
           b.width IS NOT NULL AND b.height IS NOT NULL AND b.depth IS NOT NULL
               OR b.reported_volume IS NOT NULL AS volume,
           num_nonnulls(e.opening_time, e.closing_time, e.opening_visible_time, e.closing_visible_time,
                        e.opening_reset_time, e.closing_reset_time) > 0 AS timing
    FROM public.doors d
    JOIN public.builds b ON b.id = d.build_id
    JOIN public.entrances e ON e.build_id = d.build_id
    LEFT JOIN tagged t ON t.build_id = d.build_id
), classified AS (
    SELECT *, CASE
        WHEN expandable AND tileable THEN '6. Decide by hand: expandable and tileable tags'
        WHEN tileable AND parameterization IS NOT NULL THEN '5. Tileable: formulas become its description'
        WHEN tileable THEN '4. Tileable: needs a tile'
        WHEN parameterization IS NOT NULL THEN '2. Expandable with formulas'
        WHEN expandable THEN '3. Expandable without formulas'
        ELSE '1. Fixed'
    END AS becomes
    FROM described
)
SELECT becomes,
       count(*) AS doors,
       count(*) FILTER (WHERE submission_status = 1) AS approved,
       count(*) FILTER (WHERE opening) AS with_opening,
       count(*) FILTER (WHERE volume) AS with_volume,
       count(*) FILTER (WHERE timing) AS with_timing,
       count(*) FILTER (WHERE jsonb_array_length(parameterization -> 'branches') = 0) AS formulas_without_branches,
       max(restrictions) AS most_restrictions,
       -- Every ID where someone has work to do, otherwise a few to look at.
       CASE WHEN becomes < '4' THEN (array_agg(id ORDER BY id))[1:5] ELSE array_agg(id ORDER BY id) END AS build_ids
FROM classified
GROUP BY becomes
ORDER BY becomes;

ROLLBACK;
