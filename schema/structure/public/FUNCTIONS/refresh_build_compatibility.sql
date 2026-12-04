CREATE FUNCTION public.refresh_build_compatibility(target_build_id bigint) RETURNS void
    LANGUAGE sql
    AS $$
    WITH latest_reports AS (
        SELECT DISTINCT ON (build_id, version_id)
            build_id, version_id, id AS report_id, outcome
        FROM public.build_version_reports
        WHERE (target_build_id IS NULL OR build_id = target_build_id) AND NOT server_only AND status = 'confirmed'
        ORDER BY build_id, version_id, id DESC
    ), claims AS (
        SELECT build_id, version_id, report_id, outcome
        FROM latest_reports
        UNION ALL
        SELECT declared.build_id, declared.version_id, NULL, 'declared'
        FROM public.build_versions declared
        WHERE (target_build_id IS NULL OR declared.build_id = target_build_id)
          AND NOT EXISTS (
              SELECT 1 FROM latest_reports r
              WHERE r.build_id = declared.build_id AND r.version_id = declared.version_id
          )
    ), starts AS (
        SELECT DISTINCT ON (c.build_id, v.edition) c.build_id, v.edition,
            v.major_version, v.minor_version, v.patch_number
        FROM claims c
        JOIN public.versions v ON v.id = c.version_id
        WHERE c.outcome <> 'incompatible'
        ORDER BY c.build_id, v.edition, v.major_version, v.minor_version, v.patch_number
    ), releases AS (
        SELECT s.build_id, v.id AS version_id, v.edition, v.major_version, v.minor_version, v.patch_number,
               c.report_id, c.outcome,
               c.outcome IS NOT NULL OR v.breaks_compatibility OR
                   public.minecraft_spec_excludes(
                       b.version_spec, v.edition, ARRAY[v.major_version, v.minor_version, v.patch_number]::integer[]
                   ) AS boundary
        FROM starts s
        JOIN public.builds b ON b.id = s.build_id
        JOIN public.versions v ON v.edition = s.edition AND
            (v.major_version, v.minor_version, v.patch_number) >= (s.major_version, s.minor_version, s.patch_number)
        LEFT JOIN claims c ON c.build_id = s.build_id AND c.version_id = v.id
    ), segments AS (
        SELECT *, count(*) FILTER (WHERE boundary) OVER (
            PARTITION BY build_id, edition ORDER BY major_version, minor_version, patch_number
        ) AS segment
        FROM releases
    ), compatibility AS MATERIALIZED (
        SELECT build_id, version_id,
            first_value(version_id) OVER basis AS basis_version_id,
            first_value(report_id) OVER basis AS report_id,
            first_value(outcome) OVER basis AS basis_origin
        FROM segments
        WINDOW basis AS (PARTITION BY build_id, edition, segment ORDER BY major_version, minor_version, patch_number)
    ), removed AS (
        DELETE FROM public.build_compatible_versions old
        WHERE (target_build_id IS NULL OR old.build_id = target_build_id)
          AND NOT EXISTS (
              SELECT 1 FROM compatibility c
              WHERE c.build_id = old.build_id AND c.version_id = old.version_id AND c.basis_origin <> 'incompatible'
          )
    )
    INSERT INTO public.build_compatible_versions (build_id, version_id, basis_version_id, report_id, origin)
    SELECT build_id, version_id, basis_version_id, report_id,
           CASE WHEN version_id = basis_version_id THEN basis_origin ELSE 'assumed' END
    FROM compatibility
    WHERE basis_origin <> 'incompatible'
    ORDER BY build_id, version_id
    ON CONFLICT (build_id, version_id) DO UPDATE SET
        basis_version_id = excluded.basis_version_id, report_id = excluded.report_id, origin = excluded.origin
    WHERE (build_compatible_versions.basis_version_id, build_compatible_versions.report_id, build_compatible_versions.origin)
        IS DISTINCT FROM (excluded.basis_version_id, excluded.report_id, excluded.origin);
    $$;

