CREATE FUNCTION public.backfill_build_compatibility(target_edition text) RETURNS bigint
    LANGUAGE plpgsql
    AS $$
DECLARE
    inserted bigint;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended('build compatibility', 0));

    WITH releases AS (
        SELECT id, released_at, lead(released_at) OVER release_order AS next_release,
               lead(id) OVER release_order AS next_id
        FROM public.versions
        WHERE edition = target_edition AND release_kind = 'release'
        WINDOW release_order AS (ORDER BY sort_order)
    ), candidates AS (
        SELECT b.id, b.submission_time
        FROM public.builds b
        WHERE b.release_declaration IS NULL AND (
            lower(btrim(b.version_spec)) = lower(target_edition)
            OR (
                nullif(btrim(b.version_spec), '') IS NULL AND target_edition = 'Java'
                AND b.extra_info -> 'source_submission' ->> 'origin' IN ('discord', 'paper', 'fabric')
            )
        )
          AND NOT EXISTS (SELECT 1 FROM public.build_versions WHERE build_id = b.id)
          AND NOT EXISTS (SELECT 1 FROM public.build_version_reports WHERE build_id = b.id AND status = 'confirmed')
          AND (
              EXISTS (SELECT 1 FROM public.build_source_messages WHERE build_id = b.id AND position = 0)
              OR EXISTS (SELECT 1 FROM public.build_submissions WHERE build_id = b.id AND finalization_job_id IS NOT NULL)
          )
    )
    INSERT INTO public.build_version_reports (build_id, version_id, outcome, reported_at)
    SELECT c.id, r.id, 'submission_date', c.submission_time
    FROM candidates c
    JOIN LATERAL (
        SELECT id FROM releases
        WHERE released_at <= c.submission_time
          AND (next_id IS NULL OR c.submission_time < next_release)
        ORDER BY released_at DESC LIMIT 1
    ) r ON true;

    GET DIAGNOSTICS inserted = ROW_COUNT;
    IF inserted > 0 THEN
        PERFORM public.refresh_build_compatibility(NULL);
    END IF;
    RETURN inserted;
END;
    $$;

