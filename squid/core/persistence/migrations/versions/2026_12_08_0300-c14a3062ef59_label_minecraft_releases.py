"""Give Minecraft releases catalogue labels and positions."""

# ruff: noqa: RUF001 -- The frozen SQL recognizes typographic version-range separators.
from alembic import op

revision = "c14a3062ef59"
down_revision = "a84d2e0637bc"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().exec_driver_sql(r"""
ALTER TABLE versions
    ADD COLUMN label text,
    ADD COLUMN release_kind text NOT NULL DEFAULT 'release',
    ADD COLUMN sort_order integer
""")
    op.get_bind().exec_driver_sql(r"""
ALTER TABLE versions DISABLE TRIGGER versions_capture_edit
""")
    op.get_bind().exec_driver_sql(r"""
WITH ranked AS (SELECT id, row_number() OVER (PARTITION BY edition ORDER BY major_version, minor_version, patch_number) * 1024 AS position FROM versions)
UPDATE versions v SET label = concat_ws('.', major_version, minor_version, patch_number), sort_order = ranked.position
FROM ranked WHERE ranked.id = v.id
""")
    op.get_bind().exec_driver_sql(r"""
ALTER TABLE versions ENABLE TRIGGER versions_capture_edit
""")
    op.get_bind().exec_driver_sql(r"""
ALTER TABLE versions
    ALTER COLUMN label SET NOT NULL,
    ALTER COLUMN sort_order SET NOT NULL,
    ADD CONSTRAINT versions_kind_check CHECK ((release_kind = 'release' AND label ~ '^[0-9]+[.][0-9]+[.][0-9]+$') OR (release_kind = 'beta' AND edition = 'Java' AND label ~ '^Beta [0-9]+[.][0-9]+([.][0-9]+)?(_[0-9]+)?$')),
    ADD CONSTRAINT versions_sort_order_key UNIQUE (edition, sort_order),
    DROP COLUMN major_version, DROP COLUMN minor_version, DROP COLUMN patch_number
""")
    op.get_bind().exec_driver_sql(r"""
CREATE UNIQUE INDEX versions_label_key ON versions (edition, lower(label))
""")
    op.get_bind().exec_driver_sql(r"""
CREATE OR REPLACE FUNCTION public.get_quantified_version_names() RETURNS TABLE(id smallint, quantified_name text)
    LANGUAGE plpgsql
    AS $$
BEGIN
    RETURN QUERY
    SELECT
        v.id,
        v.edition || ' ' || v.label AS quantified_name
    FROM
        versions v;
END;
$$;
""")
    op.get_bind().exec_driver_sql(r"""
CREATE OR REPLACE FUNCTION public.build_history_snapshot_v1(target_build_id bigint) RETURNS jsonb
    LANGUAGE sql STABLE
    SET timezone = 'UTC'
    AS $$
SELECT jsonb_build_object(
    'build', jsonb_build_object('submission_status', b.submission_status, 'extra_info', b.extra_info, 'width', b.width, 'height', b.height, 'depth', b.depth, 'reported_volume', b.reported_volume, 'reported_volume_approximate', b.reported_volume_approximate, 'dimensions_approximate', b.dimensions_approximate, 'completion_time', b.completion_time, 'submission_time', b.submission_time, 'category', b.category, 'ai_generated', b.ai_generated, 'version_spec', b.version_spec, 'completion_at', b.completion_at, 'completion_evidence', b.completion_evidence, 'description', b.description, 'submitter_account_id', b.submitter_account_id, 'display_name', b.display_name, 'server_address', b.server_address, 'server_coordinates', b.server_coordinates, 'server_command', b.server_command, 'source_submission_draft_id', b.source_submission_draft_id, 'sponsor_installation_id', b.sponsor_installation_id, 'sponsor_display_name', b.sponsor_display_name, 'sponsor_address', b.sponsor_address, 'sponsor_description', b.sponsor_description, 'sponsor_website_url', b.sponsor_website_url),
    'doors', (SELECT jsonb_build_object('orientation', d.orientation, 'door_width', d.door_width, 'door_height', d.door_height, 'door_depth', d.door_depth, 'expansion', d.parameterization, 'normal_opening_time', d.opening_time, 'normal_closing_time', d.closing_time, 'visible_opening_time', d.opening_visible_time, 'visible_closing_time', d.closing_visible_time, 'opening_reset_time', d.opening_reset_time, 'closing_reset_time', d.closing_reset_time, 'normal_opening_time_approximate', d.opening_time_approximate, 'normal_closing_time_approximate', d.closing_time_approximate, 'visible_opening_time_approximate', d.opening_visible_time_approximate, 'visible_closing_time_approximate', d.closing_visible_time_approximate, 'opening_reset_time_approximate', d.opening_reset_time_approximate, 'closing_reset_time_approximate', d.closing_reset_time_approximate) FROM (SELECT e.*, door.orientation, door.parameterization FROM public.entrances e JOIN public.doors door USING (build_id)) d WHERE d.build_id = b.id),
    'extenders', (SELECT jsonb_build_object('orientation', d.orientation, 'extension_length', d.extension_length, 'extender_type', d.extender_type, 'extension_time', d.extension_time, 'retraction_time', d.retraction_time, 'extension_reset_time', d.extension_reset_time, 'retraction_reset_time', d.retraction_reset_time) FROM public.extenders d WHERE d.build_id = b.id),
    'creators', COALESCE((SELECT jsonb_agg(jsonb_build_object('alias_id', a.id, 'name', a.name, 'account_id', c.account_id) ORDER BY a.id) FROM public.build_credits c JOIN public.creator_aliases a ON a.id = c.alias_id WHERE c.build_id = b.id), '[]'::jsonb),
    'credits', COALESCE((SELECT jsonb_agg(jsonb_build_object('credit_id', c.id, 'account_id', c.account_id, 'account_source', c.account_source, 'proposed_account_id', c.proposed_account_id, 'kind', c.kind, 'name', c.name, 'username', c.username, 'subject', c.subject, 'role', c.role, 'attribution', c.attribution, 'source_message_id', c.source_message_id, 'alias_id', c.alias_id) ORDER BY c.position) FROM public.build_credits c WHERE c.build_id = b.id), '[]'::jsonb),
    'versions', COALESCE((SELECT jsonb_agg(jsonb_build_object('id', v.id, 'edition', v.edition, 'label', v.label, 'data_version', v.data_version) ORDER BY v.id) FROM public.build_versions bv JOIN public.versions v ON v.id = bv.version_id WHERE bv.build_id = b.id), '[]'::jsonb),
    'tags', COALESCE((SELECT jsonb_agg(jsonb_build_object('tag_id', r.tag_id, 'value_type', r.value_type, 'numeric_value', r.numeric_value::text, 'text_value', r.text_value, 'boolean_value', r.boolean_value, 'display_unit_key', r.display_unit_key, 'display_order', r.display_order, 'evidence', r.evidence, 'origin', r.origin, 'created_by_account_id', r.created_by_account_id) ORDER BY r.tag_id) FROM public.build_tag_assignments r  WHERE r.build_id = b.id), '[]'::jsonb),
    'links', COALESCE((SELECT jsonb_agg(jsonb_build_object('url', r.url, 'media_type', r.media_type) ORDER BY r.media_type, r.url) FROM public.build_links r  WHERE r.build_id = b.id), '[]'::jsonb),
    'source_messages', COALESCE((SELECT jsonb_agg(jsonb_build_object('message_id', r.message_id) ORDER BY r.position, r.message_id) FROM public.build_source_messages r  WHERE r.build_id = b.id), '[]'::jsonb),
    'schematics', COALESCE((SELECT jsonb_agg(jsonb_build_object('id', r.id, 'file_sha256', r.file_sha256, 'is_primary', r.is_primary, 'original_filename', r.original_filename, 'uploaded_by_account_id', r.uploaded_by_account_id, 'visibility', r.visibility, 'license_code', r.license_code, 'rights_attested_at', r.rights_attested_at, 'rights_attested_by_account_id', r.rights_attested_by_account_id, 'published_at', r.published_at, 'withdrawn_at', r.withdrawn_at) ORDER BY r.id) FROM public.build_schematics r  WHERE r.build_id = b.id), '[]'::jsonb)
) || jsonb_strip_nulls(jsonb_build_object(
    'entrances', (SELECT jsonb_build_object('door_width', e.door_width, 'door_height', e.door_height, 'door_depth', e.door_depth, 'normal_opening_time', e.opening_time, 'normal_closing_time', e.closing_time, 'visible_opening_time', e.opening_visible_time, 'visible_closing_time', e.closing_visible_time, 'opening_reset_time', e.opening_reset_time, 'closing_reset_time', e.closing_reset_time, 'normal_opening_time_approximate', e.opening_time_approximate, 'normal_closing_time_approximate', e.closing_time_approximate, 'visible_opening_time_approximate', e.opening_visible_time_approximate, 'visible_closing_time_approximate', e.closing_visible_time_approximate, 'opening_reset_time_approximate', e.opening_reset_time_approximate, 'closing_reset_time_approximate', e.closing_reset_time_approximate) FROM public.entrances e WHERE e.build_id = b.id AND b.category = 'Entrance')
)) FROM public.builds b WHERE b.id = target_build_id;
$$;
""")
    op.get_bind().exec_driver_sql(r"""
CREATE OR REPLACE FUNCTION public.refresh_build_compatibility(target_build_id bigint) RETURNS void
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
        SELECT DISTINCT ON (c.build_id, v.edition, v.release_kind) c.build_id, v.edition,
            v.release_kind, v.sort_order
        FROM claims c
        JOIN public.versions v ON v.id = c.version_id
        WHERE c.outcome <> 'incompatible'
        ORDER BY c.build_id, v.edition, v.release_kind, v.sort_order
    ), releases AS (
        SELECT s.build_id, v.id AS version_id, v.edition, v.release_kind, v.sort_order,
               c.report_id, c.outcome,
               c.outcome IS NOT NULL OR v.breaks_compatibility OR
                   CASE WHEN v.release_kind = 'release' THEN public.minecraft_spec_excludes(
                       b.version_spec, v.edition, string_to_array(v.label, '.')::integer[]
                   ) ELSE EXISTS (
                       SELECT FROM regexp_split_to_table(b.version_spec, ',') AS part
                       CROSS JOIN LATERAL regexp_match(part,
                           '^\s*(?:Java\s+)?!\s*(?:Java\s+)?(Beta\s+[0-9._]+)\s*(?:(\+)|[-~–—～]\s*(Beta\s+[0-9._]+))?\s*$', 'i') AS bounds
                       JOIN versions lo ON lo.edition = v.edition AND lower(lo.label) = lower(bounds[1])
                       LEFT JOIN versions hi ON hi.edition = v.edition AND lower(hi.label) = lower(bounds[3])
                       WHERE v.sort_order >= lo.sort_order AND
                           (bounds[2] IS NOT NULL OR v.sort_order <= CASE WHEN bounds[3] IS NULL THEN lo.sort_order ELSE hi.sort_order END)
                   ) END AS boundary
        FROM starts s
        JOIN public.builds b ON b.id = s.build_id
        JOIN public.versions v ON v.edition = s.edition AND
            v.release_kind = s.release_kind AND v.sort_order >= s.sort_order
        LEFT JOIN claims c ON c.build_id = s.build_id AND c.version_id = v.id
    ), segments AS (
        SELECT *, count(*) FILTER (WHERE boundary) OVER (
            PARTITION BY build_id, edition, release_kind ORDER BY sort_order
        ) AS segment
        FROM releases
    ), compatibility AS MATERIALIZED (
        SELECT build_id, version_id,
            first_value(version_id) OVER basis AS basis_version_id,
            first_value(report_id) OVER basis AS report_id,
            first_value(outcome) OVER basis AS basis_origin
        FROM segments
        WINDOW basis AS (PARTITION BY build_id, edition, release_kind, segment ORDER BY sort_order)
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
""")
    op.get_bind().exec_driver_sql(r"""
CREATE OR REPLACE FUNCTION public.backfill_build_compatibility(target_edition text) RETURNS bigint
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
        WHERE (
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
""")


def downgrade() -> None:
    op.get_bind().exec_driver_sql(r"""
DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM versions WHERE release_kind <> 'release') THEN
        RAISE EXCEPTION 'Beta releases cannot be represented in the previous schema';
    END IF;
END $$
""")
    op.get_bind().exec_driver_sql(r"""
ALTER TABLE versions ADD COLUMN major_version smallint, ADD COLUMN minor_version smallint, ADD COLUMN patch_number smallint
""")
    op.get_bind().exec_driver_sql(r"""
ALTER TABLE versions DISABLE TRIGGER versions_capture_edit
""")
    op.get_bind().exec_driver_sql(r"""
UPDATE versions SET major_version = split_part(label, '.', 1)::smallint, minor_version = split_part(label, '.', 2)::smallint, patch_number = split_part(label, '.', 3)::smallint
""")
    op.get_bind().exec_driver_sql(r"""
ALTER TABLE versions ENABLE TRIGGER versions_capture_edit
""")
    op.get_bind().exec_driver_sql(r"""
ALTER TABLE versions ALTER COLUMN major_version SET NOT NULL, ALTER COLUMN minor_version SET NOT NULL, ALTER COLUMN patch_number SET NOT NULL,
    ADD CONSTRAINT versions_number_key UNIQUE (edition, major_version, minor_version, patch_number),
    ADD CONSTRAINT versions_number_check CHECK (major_version >= 0 AND minor_version >= 0 AND patch_number >= 0),
    DROP COLUMN label, DROP COLUMN release_kind, DROP COLUMN sort_order
""")
    op.get_bind().exec_driver_sql(r"""
CREATE OR REPLACE FUNCTION public.get_quantified_version_names() RETURNS TABLE(id smallint, quantified_name text)
    LANGUAGE plpgsql
    AS $$
BEGIN
    RETURN QUERY
    SELECT
        v.id,
        v.edition || ' ' ||
        v.major_version || '.' ||
        v.minor_version || '.' ||
        v.patch_number AS quantified_name
    FROM
        versions v;
END;
$$;
""")
    op.get_bind().exec_driver_sql(r"""
CREATE OR REPLACE FUNCTION public.build_history_snapshot_v1(target_build_id bigint) RETURNS jsonb
    LANGUAGE sql STABLE
    SET timezone = 'UTC'
    AS $$
SELECT jsonb_build_object(
    'build', jsonb_build_object('submission_status', b.submission_status, 'extra_info', b.extra_info, 'width', b.width, 'height', b.height, 'depth', b.depth, 'reported_volume', b.reported_volume, 'reported_volume_approximate', b.reported_volume_approximate, 'dimensions_approximate', b.dimensions_approximate, 'completion_time', b.completion_time, 'submission_time', b.submission_time, 'category', b.category, 'ai_generated', b.ai_generated, 'version_spec', b.version_spec, 'completion_at', b.completion_at, 'completion_evidence', b.completion_evidence, 'description', b.description, 'submitter_account_id', b.submitter_account_id, 'display_name', b.display_name, 'server_address', b.server_address, 'server_coordinates', b.server_coordinates, 'server_command', b.server_command, 'source_submission_draft_id', b.source_submission_draft_id, 'sponsor_installation_id', b.sponsor_installation_id, 'sponsor_display_name', b.sponsor_display_name, 'sponsor_address', b.sponsor_address, 'sponsor_description', b.sponsor_description, 'sponsor_website_url', b.sponsor_website_url),
    'doors', (SELECT jsonb_build_object('orientation', d.orientation, 'door_width', d.door_width, 'door_height', d.door_height, 'door_depth', d.door_depth, 'expansion', d.parameterization, 'normal_opening_time', d.opening_time, 'normal_closing_time', d.closing_time, 'visible_opening_time', d.opening_visible_time, 'visible_closing_time', d.closing_visible_time, 'opening_reset_time', d.opening_reset_time, 'closing_reset_time', d.closing_reset_time, 'normal_opening_time_approximate', d.opening_time_approximate, 'normal_closing_time_approximate', d.closing_time_approximate, 'visible_opening_time_approximate', d.opening_visible_time_approximate, 'visible_closing_time_approximate', d.closing_visible_time_approximate, 'opening_reset_time_approximate', d.opening_reset_time_approximate, 'closing_reset_time_approximate', d.closing_reset_time_approximate) FROM (SELECT e.*, door.orientation, door.parameterization FROM public.entrances e JOIN public.doors door USING (build_id)) d WHERE d.build_id = b.id),
    'extenders', (SELECT jsonb_build_object('orientation', d.orientation, 'extension_length', d.extension_length, 'extender_type', d.extender_type, 'extension_time', d.extension_time, 'retraction_time', d.retraction_time, 'extension_reset_time', d.extension_reset_time, 'retraction_reset_time', d.retraction_reset_time) FROM public.extenders d WHERE d.build_id = b.id),
    'creators', COALESCE((SELECT jsonb_agg(jsonb_build_object('alias_id', a.id, 'name', a.name, 'account_id', c.account_id) ORDER BY a.id) FROM public.build_credits c JOIN public.creator_aliases a ON a.id = c.alias_id WHERE c.build_id = b.id), '[]'::jsonb),
    'credits', COALESCE((SELECT jsonb_agg(jsonb_build_object('credit_id', c.id, 'account_id', c.account_id, 'account_source', c.account_source, 'proposed_account_id', c.proposed_account_id, 'kind', c.kind, 'name', c.name, 'username', c.username, 'subject', c.subject, 'role', c.role, 'attribution', c.attribution, 'source_message_id', c.source_message_id, 'alias_id', c.alias_id) ORDER BY c.position) FROM public.build_credits c WHERE c.build_id = b.id), '[]'::jsonb),
    'versions', COALESCE((SELECT jsonb_agg(jsonb_build_object('id', v.id, 'edition', v.edition, 'major_version', v.major_version, 'minor_version', v.minor_version, 'patch_number', v.patch_number, 'data_version', v.data_version) ORDER BY v.id) FROM public.build_versions bv JOIN public.versions v ON v.id = bv.version_id WHERE bv.build_id = b.id), '[]'::jsonb),
    'tags', COALESCE((SELECT jsonb_agg(jsonb_build_object('tag_id', r.tag_id, 'value_type', r.value_type, 'numeric_value', r.numeric_value::text, 'text_value', r.text_value, 'boolean_value', r.boolean_value, 'display_unit_key', r.display_unit_key, 'display_order', r.display_order, 'evidence', r.evidence, 'origin', r.origin, 'created_by_account_id', r.created_by_account_id) ORDER BY r.tag_id) FROM public.build_tag_assignments r  WHERE r.build_id = b.id), '[]'::jsonb),
    'links', COALESCE((SELECT jsonb_agg(jsonb_build_object('url', r.url, 'media_type', r.media_type) ORDER BY r.media_type, r.url) FROM public.build_links r  WHERE r.build_id = b.id), '[]'::jsonb),
    'source_messages', COALESCE((SELECT jsonb_agg(jsonb_build_object('message_id', r.message_id) ORDER BY r.position, r.message_id) FROM public.build_source_messages r  WHERE r.build_id = b.id), '[]'::jsonb),
    'schematics', COALESCE((SELECT jsonb_agg(jsonb_build_object('id', r.id, 'file_sha256', r.file_sha256, 'is_primary', r.is_primary, 'original_filename', r.original_filename, 'uploaded_by_account_id', r.uploaded_by_account_id, 'visibility', r.visibility, 'license_code', r.license_code, 'rights_attested_at', r.rights_attested_at, 'rights_attested_by_account_id', r.rights_attested_by_account_id, 'published_at', r.published_at, 'withdrawn_at', r.withdrawn_at) ORDER BY r.id) FROM public.build_schematics r  WHERE r.build_id = b.id), '[]'::jsonb)
) || jsonb_strip_nulls(jsonb_build_object(
    'entrances', (SELECT jsonb_build_object('door_width', e.door_width, 'door_height', e.door_height, 'door_depth', e.door_depth, 'normal_opening_time', e.opening_time, 'normal_closing_time', e.closing_time, 'visible_opening_time', e.opening_visible_time, 'visible_closing_time', e.closing_visible_time, 'opening_reset_time', e.opening_reset_time, 'closing_reset_time', e.closing_reset_time, 'normal_opening_time_approximate', e.opening_time_approximate, 'normal_closing_time_approximate', e.closing_time_approximate, 'visible_opening_time_approximate', e.opening_visible_time_approximate, 'visible_closing_time_approximate', e.closing_visible_time_approximate, 'opening_reset_time_approximate', e.opening_reset_time_approximate, 'closing_reset_time_approximate', e.closing_reset_time_approximate) FROM public.entrances e WHERE e.build_id = b.id AND b.category = 'Entrance')
)) FROM public.builds b WHERE b.id = target_build_id;
$$;
""")
    op.get_bind().exec_driver_sql(r"""
CREATE OR REPLACE FUNCTION public.refresh_build_compatibility(target_build_id bigint) RETURNS void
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
""")
    op.get_bind().exec_driver_sql(r"""
CREATE OR REPLACE FUNCTION public.backfill_build_compatibility(target_edition text) RETURNS bigint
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
        WHERE edition = target_edition
        WINDOW release_order AS (ORDER BY major_version, minor_version, patch_number)
    ), candidates AS (
        SELECT b.id, b.submission_time
        FROM public.builds b
        WHERE (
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
""")
