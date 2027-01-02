"""Call credited names and platforms by one name everywhere.

Revision ID: c2f6a8017be3
Revises: b7e4c19d52a0
Create Date: 2027-01-02 12:00:00

creator_aliases becomes credited_names, credits call Minecraft platforms what identities do, and the
attribution values that changed nothing become `explicit`. Older history snapshots keep their values.
"""

import hashlib
import json

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "c2f6a8017be3"
down_revision = "b7e4c19d52a0"
branch_labels = None
depends_on = None
compatible_with_parent = False

# JSON columns that can hold a credit.
_ANSWERS = (
    ("staged_build_edits", "answers"),
    ("submission_drafts", "answers"),
    ("submission_drafts", "edit_source"),
    ("submission_draft_changes", "operations"),
    ("submission_inference_runs", "inputs"),
    ("submission_inference_runs", "candidates"),
    ("submission_revision_proposals", "spec"),
    ("submission_revision_proposals", "before"),
    ("submission_revision_proposals", "after"),
    ("build_submissions", "content"),
    ("build_vote_sessions", "changes"),
    ("build_vote_sessions", "proposal_patch"),
)
# These keep a digest of the payload beside it.
_HASHED_PAYLOADS = (("submission_finalization_jobs", "id"), ("submission_finalization_inputs", "job_id"))
# No credit changes, so skip history, search, queue and immutability triggers.
_QUIET = (
    "build_credits",
    "submission_drafts",
    "submission_inference_runs",
    "submission_finalization_jobs",
    "submission_finalization_inputs",
    "build_vote_sessions",
)
_TRIGGERS = ("capture_edit", "enqueue_search", "reject_truncate")
_CONSTRAINTS = ("normalized_name_key", "normalized_name_folded", "pkey")

_FUNCTIONS = (
    r"""
CREATE OR REPLACE FUNCTION public.build_history_snapshot_v1(target_build_id bigint) RETURNS jsonb
    LANGUAGE sql STABLE
    SET timezone = 'UTC'
    AS $$
SELECT jsonb_build_object(
    'build', jsonb_build_object('submission_status', b.submission_status, 'extra_info', b.extra_info || jsonb_strip_nulls(jsonb_build_object(
        -- Snapshots keep the shape these names had when builds stored them in extra_info.
        'unknown_restrictions', (SELECT jsonb_object_agg(f.restriction_field, f.names) FROM (SELECT u.restriction_field, jsonb_agg(u.name ORDER BY u.position) AS names FROM public.build_unresolved_tags u WHERE u.build_id = b.id AND u.kind = 'restriction' GROUP BY u.restriction_field) f),
        'unknown_patterns', (SELECT jsonb_agg(u.name ORDER BY u.position) FROM public.build_unresolved_tags u WHERE u.build_id = b.id AND u.kind = 'pattern'),
        'unknown_showcase_tags', (SELECT jsonb_agg(u.name ORDER BY u.position) FROM public.build_unresolved_tags u WHERE u.build_id = b.id AND u.kind = 'showcase')
    )), 'retained_media_ids', b.retained_media_ids, 'width', COALESCE(b.width, (s.example #>> '{size,dimensions,0}')::integer), 'height', COALESCE(b.height, (s.example #>> '{size,dimensions,1}')::integer), 'depth', COALESCE(b.depth, (s.example #>> '{size,dimensions,2}')::integer), 'reported_volume', COALESCE(b.reported_volume, (s.example #>> '{size,reported_volume}')::bigint), 'reported_volume_approximate', b.reported_volume_approximate OR COALESCE((s.example #>> '{size,reported_volume_approximate}')::boolean, false), 'dimensions_approximate', b.dimensions_approximate OR COALESCE((s.example #>> '{size,dimensions_approximate}')::boolean, false), 'completion_time', b.completion_time, 'submission_time', b.submission_time, 'category', initcap(b.category), 'ai_generated', b.ai_generated, 'record_eligible', b.record_eligible, 'version_spec', b.version_spec, 'unresolved_versions', b.unresolved_versions, 'timing_convention', b.timing_convention, 'completion_at', b.completion_at, 'completion_evidence', b.completion_evidence, 'description', b.description, 'submitter_account_id', b.submitter_account_id, 'display_name', b.display_name, 'server_address', b.server_address, 'server_coordinates', b.server_coordinates, 'server_command', b.server_command, 'source_submission_draft_id', b.source_submission_draft_id, 'sponsor_installation_id', b.sponsor_installation_id, 'sponsor_display_name', b.sponsor_display_name, 'sponsor_address', b.sponsor_address, 'sponsor_description', b.sponsor_description, 'sponsor_website_url', b.sponsor_website_url, 'predecessor_id', b.predecessor_id, 'iteration_note', b.iteration_note),
    'doors', (SELECT jsonb_build_object('orientation', d.orientation, 'door_width', COALESCE(d.door_width, (s.example #>> '{door_dimensions,0}')::integer), 'door_height', COALESCE(d.door_height, (s.example #>> '{door_dimensions,1}')::integer), 'door_depth', COALESCE(d.door_depth, (s.example #>> '{door_dimensions,2}')::integer), 'expansion', d.scaling -> 'formulas', 'normal_opening_time', COALESCE(d.opening_time, (s.example ->> 'normal_opening_time')::bigint), 'normal_closing_time', COALESCE(d.closing_time, (s.example ->> 'normal_closing_time')::bigint), 'visible_opening_time', COALESCE(d.opening_visible_time, (s.example ->> 'visible_opening_time')::bigint), 'visible_closing_time', COALESCE(d.closing_visible_time, (s.example ->> 'visible_closing_time')::bigint), 'opening_reset_time', COALESCE(d.opening_reset_time, (s.example ->> 'opening_reset_time')::bigint), 'closing_reset_time', COALESCE(d.closing_reset_time, (s.example ->> 'closing_reset_time')::bigint), 'normal_opening_time_approximate', d.opening_time_approximate OR COALESCE((s.example ->> 'normal_opening_time_approximate')::boolean, false), 'normal_closing_time_approximate', d.closing_time_approximate OR COALESCE((s.example ->> 'normal_closing_time_approximate')::boolean, false), 'visible_opening_time_approximate', d.opening_visible_time_approximate OR COALESCE((s.example ->> 'visible_opening_time_approximate')::boolean, false), 'visible_closing_time_approximate', d.closing_visible_time_approximate OR COALESCE((s.example ->> 'visible_closing_time_approximate')::boolean, false), 'opening_reset_time_approximate', d.opening_reset_time_approximate OR COALESCE((s.example ->> 'opening_reset_time_approximate')::boolean, false), 'closing_reset_time_approximate', d.closing_reset_time_approximate OR COALESCE((s.example ->> 'closing_reset_time_approximate')::boolean, false)) || jsonb_strip_nulls(jsonb_build_object('tile', d.scaling -> 'tile')) FROM (SELECT e.*, door.orientation, door.scaling FROM public.entrances e JOIN public.doors door USING (build_id)) d WHERE d.build_id = b.id),
    'extenders', (SELECT jsonb_build_object('orientation', d.orientation, 'extension_length', d.extension_length, 'extender_type', d.extender_type, 'extension_time', d.extension_time, 'retraction_time', d.retraction_time, 'extension_reset_time', d.extension_reset_time, 'retraction_reset_time', d.retraction_reset_time, 'extension_time_approximate', d.extension_time_approximate, 'retraction_time_approximate', d.retraction_time_approximate, 'extension_reset_time_approximate', d.extension_reset_time_approximate, 'retraction_reset_time_approximate', d.retraction_reset_time_approximate) FROM public.extenders d WHERE d.build_id = b.id),
    'creators', COALESCE((SELECT jsonb_agg(jsonb_build_object('alias_id', a.id, 'name', a.name, 'creator_id', c.creator_id) ORDER BY a.id) FROM public.build_credits c JOIN public.credited_names a ON a.id = c.name_id WHERE c.build_id = b.id), '[]'::jsonb),
    'credits', COALESCE((SELECT jsonb_agg(jsonb_build_object('credit_id', c.id, 'creator_id', c.creator_id, 'creator_source', c.creator_source, 'proposed_creator_id', c.proposed_creator_id, 'kind', c.kind, 'name', c.name, 'username', c.username, 'subject', c.subject, 'role', c.role, 'display_role', c.display_role, 'attribution', c.attribution, 'source_message_id', c.source_message_id, 'alias_id', c.name_id) ORDER BY c.position) FROM public.build_credits c WHERE c.build_id = b.id), '[]'::jsonb),
    'versions', COALESCE((SELECT jsonb_agg(jsonb_build_object('id', v.id, 'edition', v.edition, 'label', v.label, 'data_version', v.data_version) ORDER BY v.id) FROM public.build_versions bv JOIN public.versions v ON v.id = bv.version_id WHERE bv.build_id = b.id), '[]'::jsonb),
    'tags', COALESCE((SELECT jsonb_agg(jsonb_build_object('tag_id', r.tag_id, 'value_type', r.value_type, 'numeric_value', r.numeric_value::text, 'text_value', r.text_value, 'boolean_value', r.boolean_value, 'display_unit_key', r.display_unit_key, 'display_order', r.display_order, 'evidence', r.evidence, 'origin', r.origin, 'definition_revision', r.definition_revision, 'inherited_from', r.inherited_from, 'created_by_account_id', r.created_by_account_id) ORDER BY r.tag_id) FROM public.build_tag_assignments r  WHERE r.build_id = b.id), '[]'::jsonb),
    'links', COALESCE((SELECT jsonb_agg(jsonb_build_object('url', r.url, 'media_type', r.media_type) ORDER BY r.media_type, r.url) FROM public.build_links r  WHERE r.build_id = b.id), '[]'::jsonb),
    'source_messages', COALESCE((SELECT jsonb_agg(jsonb_build_object('message_id', r.message_id) ORDER BY r.position, r.message_id) FROM public.build_source_messages r  WHERE r.build_id = b.id), '[]'::jsonb),
    'schematics', COALESCE((SELECT jsonb_agg(jsonb_build_object('id', r.id, 'file_sha256', r.file_sha256, 'is_primary', r.is_primary, 'original_filename', r.original_filename, 'uploaded_by_account_id', r.uploaded_by_account_id, 'visibility', r.visibility, 'license_code', r.license_code, 'rights_attested_at', r.rights_attested_at, 'rights_attested_by_account_id', r.rights_attested_by_account_id, 'published_at', r.published_at, 'withdrawn_at', r.withdrawn_at) || CASE WHEN r.launches = '[]' THEN '{}' ELSE jsonb_build_object('launches', r.launches) END ORDER BY r.id) FROM public.build_schematics r  WHERE r.build_id = b.id), '[]'::jsonb)
) || jsonb_strip_nulls(jsonb_build_object(
    'entrances', (SELECT jsonb_build_object('door_width', e.door_width, 'door_height', e.door_height, 'door_depth', e.door_depth, 'normal_opening_time', e.opening_time, 'normal_closing_time', e.closing_time, 'visible_opening_time', e.opening_visible_time, 'visible_closing_time', e.closing_visible_time, 'opening_reset_time', e.opening_reset_time, 'closing_reset_time', e.closing_reset_time, 'normal_opening_time_approximate', e.opening_time_approximate, 'normal_closing_time_approximate', e.closing_time_approximate, 'visible_opening_time_approximate', e.opening_visible_time_approximate, 'visible_closing_time_approximate', e.closing_visible_time_approximate, 'opening_reset_time_approximate', e.opening_reset_time_approximate, 'closing_reset_time_approximate', e.closing_reset_time_approximate) FROM public.entrances e WHERE e.build_id = b.id AND b.category = 'Entrance'),
    'flying_machines', (SELECT jsonb_build_object('modes', COALESCE((SELECT jsonb_agg(jsonb_build_object('displacement', jsonb_build_array(m.dx, m.dy, m.dz), 'cycle_time', m.cycle_time, 'push_limit', m.push_limit, 'pinhole_size', m.pinhole_size) ORDER BY m.speed DESC, m.cycle_time, m.dx, m.dy, m.dz) FROM public.flying_machine_modes m WHERE m.build_id = f.build_id), '[]'::jsonb)) FROM public.flying_machines f WHERE f.build_id = b.id),
    'catalogue_entries', (SELECT jsonb_agg(jsonb_build_object('catalogue', r.catalogue, 'entry_id', r.entry_id) ORDER BY r.catalogue) FROM public.build_catalogue_entries r WHERE r.build_id = b.id)
))
FROM public.builds b
-- An expandable or tileable door keeps the measurements of the pictured door here, not in its columns.
LEFT JOIN LATERAL (SELECT scaling -> 'example' AS example FROM public.doors WHERE build_id = b.id) s ON true
WHERE b.id = target_build_id;
$$;
""",
    r"""
CREATE OR REPLACE FUNCTION public.build_history_credit_names_account(credit jsonb, target_account integer) RETURNS boolean
    LANGUAGE sql STABLE
    AS $$
SELECT COALESCE(credit->'account_id' = to_jsonb(target_account), false)
OR (credit->>'creator_id')::integer IN (SELECT public.account_creator_ids(target_account))
OR EXISTS (
    SELECT 1 FROM public.account_identities AS identity
    WHERE identity.account_id = target_account
      AND identity.subject = credit->>'subject'
      AND identity.provider = replace(credit->>'kind', 'minecraft_', '')
);
$$;
""",
    r"""
CREATE OR REPLACE FUNCTION public.capture_build_edit_trigger() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    old_value jsonb;
    new_value jsonb;
    ignored text[] := ARRAY[]::text[];
    build_ids bigint[];
    target bigint;
BEGIN
    IF TG_OP = 'TRUNCATE' THEN
        RAISE EXCEPTION 'Use DELETE inside a build editing scope instead of TRUNCATE' USING ERRCODE = '55000';
    END IF;
    old_value := CASE WHEN TG_OP = 'INSERT' THEN NULL ELSE to_jsonb(OLD) END;
    new_value := CASE WHEN TG_OP = 'DELETE' THEN NULL ELSE to_jsonb(NEW) END;
    IF TG_TABLE_NAME = 'builds' THEN
        ignored := ARRAY['embedding', 'locked_at', 'lock_token', 'lock_expires_at', 'revision', 'edited_time'];
    ELSIF TG_TABLE_NAME = 'build_tag_assignments' THEN
        ignored := ARRAY['created_at', 'updated_at'];
    ELSIF TG_TABLE_NAME = 'build_schematics' THEN
        -- The history contract retains attachment/publication metadata, not recomputable analyses.
        SELECT jsonb_object_agg(key, value) INTO old_value FROM jsonb_each(old_value)
        WHERE key = ANY(ARRAY['id','build_id','file_sha256','is_primary','original_filename',
            'uploaded_by_account_id','visibility','license_code','rights_attested_at',
            'rights_attested_by_account_id','published_at','withdrawn_at','launches']);
        SELECT jsonb_object_agg(key, value) INTO new_value FROM jsonb_each(new_value)
        WHERE key = ANY(ARRAY['id','build_id','file_sha256','is_primary','original_filename',
            'uploaded_by_account_id','visibility','license_code','rights_attested_at',
            'rights_attested_by_account_id','published_at','withdrawn_at','launches']);
    ELSIF TG_TABLE_NAME = 'credited_names' THEN
        ignored := ARRAY['normalized_name','created_at'];
    END IF;
    IF (old_value - ignored) IS NOT DISTINCT FROM (new_value - ignored) THEN
        RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
    END IF;
    IF TG_TABLE_NAME = 'credited_names' THEN
        SELECT array_agg(build_id ORDER BY build_id) INTO build_ids FROM public.build_credits
        WHERE name_id IN ((old_value->>'id')::bigint, (new_value->>'id')::bigint);
    ELSIF TG_TABLE_NAME = 'versions' THEN
        SELECT array_agg(build_id ORDER BY build_id) INTO build_ids FROM public.build_versions
        WHERE version_id IN ((old_value->>'id')::bigint, (new_value->>'id')::bigint);
    ELSIF TG_TABLE_NAME = 'builds' THEN
        build_ids := ARRAY[(old_value->>'id')::bigint, (new_value->>'id')::bigint];
    ELSE
        build_ids := ARRAY[(old_value->>'build_id')::bigint, (new_value->>'build_id')::bigint];
    END IF;
    FOR target IN SELECT DISTINCT value FROM unnest(build_ids) AS value WHERE value IS NOT NULL ORDER BY value LOOP
        PERFORM public.capture_build_edit(target);
    END LOOP;
    RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END;
$$;
""",
    r"""
CREATE OR REPLACE FUNCTION public.credit_creators(target_build_id bigint DEFAULT NULL)
RETURNS TABLE(build_id bigint, "position" smallint, creator_id integer, public_id uuid, account_id integer, published boolean, name text, role text)
LANGUAGE sql STABLE AS $$
    SELECT c.build_id, c.position, COALESCE(reviewed.id, matched.id), COALESCE(reviewed.public_id, matched.public_id),
        COALESCE(reviewed.account_id, matched.account_id),
        COALESCE(NOT reviewed.hidden, NOT matched.hidden AND i.is_public), c.name, c.role
    FROM public.build_credits c
    LEFT JOIN public.creators reviewed ON reviewed.id = c.creator_id
    LEFT JOIN public.account_identities i ON c.creator_id IS NULL AND c.creator_source = 'automatic'
        AND i.subject = c.subject AND i.provider = c.kind
    LEFT JOIN public.creators matched ON matched.account_id = i.account_id
    WHERE (reviewed.id IS NOT NULL OR matched.id IS NOT NULL)
      AND (target_build_id IS NULL OR c.build_id = target_build_id);
$$;
""",
    r"""
CREATE OR REPLACE FUNCTION public.enqueue_build_change() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    target_build_id bigint;
    target_kind text;
    previous_kind text;
    build_exists boolean := true;
    build_deleted boolean := TG_TABLE_NAME = 'builds' AND TG_OP = 'DELETE';
BEGIN
    IF TG_TABLE_NAME = 'builds' THEN
        target_build_id := CASE WHEN TG_OP = 'DELETE' THEN OLD.id ELSE NEW.id END;
        target_kind := CASE WHEN TG_OP = 'DELETE' THEN OLD.category ELSE NEW.category END;
        IF TG_OP = 'UPDATE' THEN
            previous_kind := OLD.category;
        END IF;
    ELSE
        -- When the row is going away with its build, the build's own trigger queues the deletion.
        target_build_id := CASE WHEN TG_OP = 'DELETE' THEN OLD.build_id ELSE NEW.build_id END;
        SELECT category INTO target_kind FROM public.builds WHERE id = target_build_id;
        build_exists := FOUND;
    END IF;

    IF TG_TABLE_NAME = 'build_credits' THEN
        IF TG_OP <> 'DELETE' AND NEW.name_id IS NOT NULL THEN
            PERFORM public.upsert_search_projection_request('metadata', 'creator:' || NEW.name_id::text, 'upsert');
        END IF;
        IF TG_OP <> 'INSERT' AND OLD.name_id IS NOT NULL THEN
            PERFORM public.upsert_search_projection_request('metadata', 'creator:' || OLD.name_id::text, 'upsert');
        END IF;
    ELSIF TG_TABLE_NAME = 'builds' AND TG_OP = 'UPDATE' THEN
        IF NEW.submission_status IS DISTINCT FROM OLD.submission_status THEN
            PERFORM public.upsert_search_projection_request('metadata', 'creator:' || c.name_id::text, 'upsert')
            FROM (SELECT DISTINCT name_id FROM public.build_credits WHERE build_id = NEW.id AND name_id IS NOT NULL ORDER BY name_id) c;
        END IF;
    END IF;

    -- A change to a link elsewhere queues only the Discord sync.
    IF TG_TABLE_NAME NOT IN ('build_links', 'build_catalogue_entries') THEN
        PERFORM public.upsert_search_projection_request(
            'build', target_build_id::text, CASE WHEN build_deleted THEN 'delete' ELSE 'upsert' END
        );

        IF target_kind IN ('door', 'extender', 'entrance', 'utility', 'flying_machine') OR previous_kind IN ('door', 'extender', 'entrance', 'utility', 'flying_machine') THEN
            -- One item per build and kind; a build moving between kinds affects both. Deleted builds
            -- keep their ID, so the worker can still find the records they leave. As in the
            -- upsert_*_request functions, clearing the claim token keeps an older worker from
            -- acknowledging the new request.
            INSERT INTO public.record_recompute_queue
                (scope_key, build_kind, target, build_id, reasons, enqueued_at, available_at)
            SELECT kind || ':build:' || target_build_id, kind, 'build', target_build_id,
                '["source_change"]'::jsonb, now(), now()
            FROM (
                SELECT DISTINCT kind FROM unnest(ARRAY[target_kind, previous_kind]) AS kinds(kind)
                WHERE kind IN ('door', 'extender', 'entrance', 'utility', 'flying_machine')
            ) AS affected
            ORDER BY kind
            ON CONFLICT (scope_key) DO UPDATE
            SET enqueued_at = EXCLUDED.enqueued_at,
                available_at = EXCLUDED.available_at,
                attempts = 0,
                claimed_at = NULL,
                claim_token = NULL,
                last_error = NULL;
        END IF;
    END IF;

    IF build_deleted THEN
        PERFORM public.upsert_discord_sync_request('build', target_build_id::text, 'delete');
    ELSIF build_exists THEN
        PERFORM public.upsert_discord_sync_request('build', target_build_id::text, 'refresh');

        -- A review card embeds the build it is voting on, so a build change makes the
        -- session's cards stale too. Their posts are keyed by session, not by build, so
        -- the sessions have to be enqueued in their own right.
        PERFORM public.upsert_discord_sync_request('vote_session', bvs.vote_session_id::text, 'refresh')
        FROM public.build_vote_sessions bvs
        WHERE bvs.build_id = target_build_id;
    END IF;
    RETURN NULL;
END;
$$;
""",
    r"""
CREATE OR REPLACE FUNCTION public.enqueue_identity_credited_builds() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    PERFORM public.upsert_search_projection_request('build', credited.build_id::text, 'upsert')
    FROM (
        SELECT DISTINCT bc.build_id
        FROM public.build_credits bc
        JOIN (VALUES (OLD.provider, OLD.subject), (NEW.provider, NEW.subject)) AS changed(provider, subject)
            ON bc.subject = changed.subject
            AND bc.kind = changed.provider
        ORDER BY bc.build_id
    ) AS credited;
    RETURN NULL;
END;
$$;
""",
    r"""
CREATE OR REPLACE FUNCTION public.enqueue_metadata_search_projection() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    target_id bigint;
    target_kind text;
    target_action text := 'upsert';
BEGIN
    target_kind := CASE TG_TABLE_NAME
        WHEN 'tag_definitions' THEN 'tag'
        WHEN 'tag_aliases' THEN 'tag'
        WHEN 'credited_names' THEN 'creator'
        WHEN 'versions' THEN 'version'
    END;
    IF TG_TABLE_NAME = 'tag_aliases' THEN
        target_id := CASE WHEN TG_OP = 'DELETE' THEN OLD.tag_id ELSE NEW.tag_id END;
    ELSE
        target_id := CASE WHEN TG_OP = 'DELETE' THEN OLD.id ELSE NEW.id END;
    END IF;
    IF TG_OP = 'DELETE' AND TG_TABLE_NAME <> 'tag_aliases' THEN
        target_action := 'delete';
    END IF;

    PERFORM public.upsert_search_projection_request(
        'metadata', target_kind || ':' || target_id::text, target_action
    );

    -- Builds show the names of their tags, creators, and versions, so their documents are stale too.
    IF TG_TABLE_NAME IN ('tag_definitions', 'tag_aliases') THEN
        PERFORM
            public.upsert_search_projection_request('build', assignment.build_id::text, 'upsert'),
            public.upsert_discord_sync_request('build', assignment.build_id::text, 'refresh')
        FROM public.build_tag_assignments assignment
        WHERE assignment.tag_id = target_id;
    ELSIF TG_TABLE_NAME = 'credited_names' THEN
        PERFORM public.upsert_search_projection_request('build', bc.build_id::text, 'upsert')
        FROM public.build_credits bc
        WHERE bc.name_id = target_id;
    ELSIF TG_TABLE_NAME = 'versions' THEN
        PERFORM public.upsert_search_projection_request('build', bv.build_id::text, 'upsert')
        FROM public.build_versions bv
        WHERE bv.version_id = target_id;
    END IF;
    RETURN NULL;
END;
$$;
""",
)

_PREVIOUS_FUNCTIONS = (
    r"""
CREATE OR REPLACE FUNCTION public.build_history_snapshot_v1(target_build_id bigint) RETURNS jsonb
    LANGUAGE sql STABLE
    SET timezone = 'UTC'
    AS $$
SELECT jsonb_build_object(
    'build', jsonb_build_object('submission_status', b.submission_status, 'extra_info', b.extra_info || jsonb_strip_nulls(jsonb_build_object(
        -- Snapshots keep the shape these names had when builds stored them in extra_info.
        'unknown_restrictions', (SELECT jsonb_object_agg(f.restriction_field, f.names) FROM (SELECT u.restriction_field, jsonb_agg(u.name ORDER BY u.position) AS names FROM public.build_unresolved_tags u WHERE u.build_id = b.id AND u.kind = 'restriction' GROUP BY u.restriction_field) f),
        'unknown_patterns', (SELECT jsonb_agg(u.name ORDER BY u.position) FROM public.build_unresolved_tags u WHERE u.build_id = b.id AND u.kind = 'pattern'),
        'unknown_showcase_tags', (SELECT jsonb_agg(u.name ORDER BY u.position) FROM public.build_unresolved_tags u WHERE u.build_id = b.id AND u.kind = 'showcase')
    )), 'retained_media_ids', b.retained_media_ids, 'width', COALESCE(b.width, (s.example #>> '{size,dimensions,0}')::integer), 'height', COALESCE(b.height, (s.example #>> '{size,dimensions,1}')::integer), 'depth', COALESCE(b.depth, (s.example #>> '{size,dimensions,2}')::integer), 'reported_volume', COALESCE(b.reported_volume, (s.example #>> '{size,reported_volume}')::bigint), 'reported_volume_approximate', b.reported_volume_approximate OR COALESCE((s.example #>> '{size,reported_volume_approximate}')::boolean, false), 'dimensions_approximate', b.dimensions_approximate OR COALESCE((s.example #>> '{size,dimensions_approximate}')::boolean, false), 'completion_time', b.completion_time, 'submission_time', b.submission_time, 'category', initcap(b.category), 'ai_generated', b.ai_generated, 'record_eligible', b.record_eligible, 'version_spec', b.version_spec, 'unresolved_versions', b.unresolved_versions, 'timing_convention', b.timing_convention, 'completion_at', b.completion_at, 'completion_evidence', b.completion_evidence, 'description', b.description, 'submitter_account_id', b.submitter_account_id, 'display_name', b.display_name, 'server_address', b.server_address, 'server_coordinates', b.server_coordinates, 'server_command', b.server_command, 'source_submission_draft_id', b.source_submission_draft_id, 'sponsor_installation_id', b.sponsor_installation_id, 'sponsor_display_name', b.sponsor_display_name, 'sponsor_address', b.sponsor_address, 'sponsor_description', b.sponsor_description, 'sponsor_website_url', b.sponsor_website_url, 'predecessor_id', b.predecessor_id, 'iteration_note', b.iteration_note),
    'doors', (SELECT jsonb_build_object('orientation', d.orientation, 'door_width', COALESCE(d.door_width, (s.example #>> '{door_dimensions,0}')::integer), 'door_height', COALESCE(d.door_height, (s.example #>> '{door_dimensions,1}')::integer), 'door_depth', COALESCE(d.door_depth, (s.example #>> '{door_dimensions,2}')::integer), 'expansion', d.scaling -> 'formulas', 'normal_opening_time', COALESCE(d.opening_time, (s.example ->> 'normal_opening_time')::bigint), 'normal_closing_time', COALESCE(d.closing_time, (s.example ->> 'normal_closing_time')::bigint), 'visible_opening_time', COALESCE(d.opening_visible_time, (s.example ->> 'visible_opening_time')::bigint), 'visible_closing_time', COALESCE(d.closing_visible_time, (s.example ->> 'visible_closing_time')::bigint), 'opening_reset_time', COALESCE(d.opening_reset_time, (s.example ->> 'opening_reset_time')::bigint), 'closing_reset_time', COALESCE(d.closing_reset_time, (s.example ->> 'closing_reset_time')::bigint), 'normal_opening_time_approximate', d.opening_time_approximate OR COALESCE((s.example ->> 'normal_opening_time_approximate')::boolean, false), 'normal_closing_time_approximate', d.closing_time_approximate OR COALESCE((s.example ->> 'normal_closing_time_approximate')::boolean, false), 'visible_opening_time_approximate', d.opening_visible_time_approximate OR COALESCE((s.example ->> 'visible_opening_time_approximate')::boolean, false), 'visible_closing_time_approximate', d.closing_visible_time_approximate OR COALESCE((s.example ->> 'visible_closing_time_approximate')::boolean, false), 'opening_reset_time_approximate', d.opening_reset_time_approximate OR COALESCE((s.example ->> 'opening_reset_time_approximate')::boolean, false), 'closing_reset_time_approximate', d.closing_reset_time_approximate OR COALESCE((s.example ->> 'closing_reset_time_approximate')::boolean, false)) || jsonb_strip_nulls(jsonb_build_object('tile', d.scaling -> 'tile')) FROM (SELECT e.*, door.orientation, door.scaling FROM public.entrances e JOIN public.doors door USING (build_id)) d WHERE d.build_id = b.id),
    'extenders', (SELECT jsonb_build_object('orientation', d.orientation, 'extension_length', d.extension_length, 'extender_type', d.extender_type, 'extension_time', d.extension_time, 'retraction_time', d.retraction_time, 'extension_reset_time', d.extension_reset_time, 'retraction_reset_time', d.retraction_reset_time, 'extension_time_approximate', d.extension_time_approximate, 'retraction_time_approximate', d.retraction_time_approximate, 'extension_reset_time_approximate', d.extension_reset_time_approximate, 'retraction_reset_time_approximate', d.retraction_reset_time_approximate) FROM public.extenders d WHERE d.build_id = b.id),
    'creators', COALESCE((SELECT jsonb_agg(jsonb_build_object('alias_id', a.id, 'name', a.name, 'creator_id', c.creator_id) ORDER BY a.id) FROM public.build_credits c JOIN public.creator_aliases a ON a.id = c.alias_id WHERE c.build_id = b.id), '[]'::jsonb),
    'credits', COALESCE((SELECT jsonb_agg(jsonb_build_object('credit_id', c.id, 'creator_id', c.creator_id, 'creator_source', c.creator_source, 'proposed_creator_id', c.proposed_creator_id, 'kind', c.kind, 'name', c.name, 'username', c.username, 'subject', c.subject, 'role', c.role, 'display_role', c.display_role, 'attribution', c.attribution, 'source_message_id', c.source_message_id, 'alias_id', c.alias_id) ORDER BY c.position) FROM public.build_credits c WHERE c.build_id = b.id), '[]'::jsonb),
    'versions', COALESCE((SELECT jsonb_agg(jsonb_build_object('id', v.id, 'edition', v.edition, 'label', v.label, 'data_version', v.data_version) ORDER BY v.id) FROM public.build_versions bv JOIN public.versions v ON v.id = bv.version_id WHERE bv.build_id = b.id), '[]'::jsonb),
    'tags', COALESCE((SELECT jsonb_agg(jsonb_build_object('tag_id', r.tag_id, 'value_type', r.value_type, 'numeric_value', r.numeric_value::text, 'text_value', r.text_value, 'boolean_value', r.boolean_value, 'display_unit_key', r.display_unit_key, 'display_order', r.display_order, 'evidence', r.evidence, 'origin', r.origin, 'definition_revision', r.definition_revision, 'inherited_from', r.inherited_from, 'created_by_account_id', r.created_by_account_id) ORDER BY r.tag_id) FROM public.build_tag_assignments r  WHERE r.build_id = b.id), '[]'::jsonb),
    'links', COALESCE((SELECT jsonb_agg(jsonb_build_object('url', r.url, 'media_type', r.media_type) ORDER BY r.media_type, r.url) FROM public.build_links r  WHERE r.build_id = b.id), '[]'::jsonb),
    'source_messages', COALESCE((SELECT jsonb_agg(jsonb_build_object('message_id', r.message_id) ORDER BY r.position, r.message_id) FROM public.build_source_messages r  WHERE r.build_id = b.id), '[]'::jsonb),
    'schematics', COALESCE((SELECT jsonb_agg(jsonb_build_object('id', r.id, 'file_sha256', r.file_sha256, 'is_primary', r.is_primary, 'original_filename', r.original_filename, 'uploaded_by_account_id', r.uploaded_by_account_id, 'visibility', r.visibility, 'license_code', r.license_code, 'rights_attested_at', r.rights_attested_at, 'rights_attested_by_account_id', r.rights_attested_by_account_id, 'published_at', r.published_at, 'withdrawn_at', r.withdrawn_at) || CASE WHEN r.launches = '[]' THEN '{}' ELSE jsonb_build_object('launches', r.launches) END ORDER BY r.id) FROM public.build_schematics r  WHERE r.build_id = b.id), '[]'::jsonb)
) || jsonb_strip_nulls(jsonb_build_object(
    'entrances', (SELECT jsonb_build_object('door_width', e.door_width, 'door_height', e.door_height, 'door_depth', e.door_depth, 'normal_opening_time', e.opening_time, 'normal_closing_time', e.closing_time, 'visible_opening_time', e.opening_visible_time, 'visible_closing_time', e.closing_visible_time, 'opening_reset_time', e.opening_reset_time, 'closing_reset_time', e.closing_reset_time, 'normal_opening_time_approximate', e.opening_time_approximate, 'normal_closing_time_approximate', e.closing_time_approximate, 'visible_opening_time_approximate', e.opening_visible_time_approximate, 'visible_closing_time_approximate', e.closing_visible_time_approximate, 'opening_reset_time_approximate', e.opening_reset_time_approximate, 'closing_reset_time_approximate', e.closing_reset_time_approximate) FROM public.entrances e WHERE e.build_id = b.id AND b.category = 'Entrance'),
    'flying_machines', (SELECT jsonb_build_object('modes', COALESCE((SELECT jsonb_agg(jsonb_build_object('displacement', jsonb_build_array(m.dx, m.dy, m.dz), 'cycle_time', m.cycle_time, 'push_limit', m.push_limit, 'pinhole_size', m.pinhole_size) ORDER BY m.speed DESC, m.cycle_time, m.dx, m.dy, m.dz) FROM public.flying_machine_modes m WHERE m.build_id = f.build_id), '[]'::jsonb)) FROM public.flying_machines f WHERE f.build_id = b.id),
    'catalogue_entries', (SELECT jsonb_agg(jsonb_build_object('catalogue', r.catalogue, 'entry_id', r.entry_id) ORDER BY r.catalogue) FROM public.build_catalogue_entries r WHERE r.build_id = b.id)
))
FROM public.builds b
-- An expandable or tileable door keeps the measurements of the pictured door here, not in its columns.
LEFT JOIN LATERAL (SELECT scaling -> 'example' AS example FROM public.doors WHERE build_id = b.id) s ON true
WHERE b.id = target_build_id;
$$;
""",
    r"""
CREATE OR REPLACE FUNCTION public.build_history_credit_names_account(credit jsonb, target_account integer) RETURNS boolean
    LANGUAGE sql STABLE
    AS $$
SELECT COALESCE(credit->'account_id' = to_jsonb(target_account), false)
OR (credit->>'creator_id')::integer IN (SELECT public.account_creator_ids(target_account))
OR EXISTS (
    SELECT 1 FROM public.account_identities AS identity
    WHERE identity.account_id = target_account
      AND identity.subject = credit->>'subject'
      AND identity.provider = CASE credit->>'kind'
          WHEN 'discord' THEN 'discord'
          WHEN 'minecraft_java' THEN 'java'
          WHEN 'minecraft_bedrock' THEN 'bedrock'
      END
);
$$;
""",
    r"""
CREATE OR REPLACE FUNCTION public.capture_build_edit_trigger() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    old_value jsonb;
    new_value jsonb;
    ignored text[] := ARRAY[]::text[];
    build_ids bigint[];
    target bigint;
BEGIN
    IF TG_OP = 'TRUNCATE' THEN
        RAISE EXCEPTION 'Use DELETE inside a build editing scope instead of TRUNCATE' USING ERRCODE = '55000';
    END IF;
    old_value := CASE WHEN TG_OP = 'INSERT' THEN NULL ELSE to_jsonb(OLD) END;
    new_value := CASE WHEN TG_OP = 'DELETE' THEN NULL ELSE to_jsonb(NEW) END;
    IF TG_TABLE_NAME = 'builds' THEN
        ignored := ARRAY['embedding', 'locked_at', 'lock_token', 'lock_expires_at', 'revision', 'edited_time'];
    ELSIF TG_TABLE_NAME = 'build_tag_assignments' THEN
        ignored := ARRAY['created_at', 'updated_at'];
    ELSIF TG_TABLE_NAME = 'build_schematics' THEN
        -- The history contract retains attachment/publication metadata, not recomputable analyses.
        SELECT jsonb_object_agg(key, value) INTO old_value FROM jsonb_each(old_value)
        WHERE key = ANY(ARRAY['id','build_id','file_sha256','is_primary','original_filename',
            'uploaded_by_account_id','visibility','license_code','rights_attested_at',
            'rights_attested_by_account_id','published_at','withdrawn_at','launches']);
        SELECT jsonb_object_agg(key, value) INTO new_value FROM jsonb_each(new_value)
        WHERE key = ANY(ARRAY['id','build_id','file_sha256','is_primary','original_filename',
            'uploaded_by_account_id','visibility','license_code','rights_attested_at',
            'rights_attested_by_account_id','published_at','withdrawn_at','launches']);
    ELSIF TG_TABLE_NAME = 'creator_aliases' THEN
        ignored := ARRAY['normalized_name','created_at'];
    END IF;
    IF (old_value - ignored) IS NOT DISTINCT FROM (new_value - ignored) THEN
        RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
    END IF;
    IF TG_TABLE_NAME = 'creator_aliases' THEN
        SELECT array_agg(build_id ORDER BY build_id) INTO build_ids FROM public.build_credits
        WHERE alias_id IN ((old_value->>'id')::bigint, (new_value->>'id')::bigint);
    ELSIF TG_TABLE_NAME = 'versions' THEN
        SELECT array_agg(build_id ORDER BY build_id) INTO build_ids FROM public.build_versions
        WHERE version_id IN ((old_value->>'id')::bigint, (new_value->>'id')::bigint);
    ELSIF TG_TABLE_NAME = 'builds' THEN
        build_ids := ARRAY[(old_value->>'id')::bigint, (new_value->>'id')::bigint];
    ELSE
        build_ids := ARRAY[(old_value->>'build_id')::bigint, (new_value->>'build_id')::bigint];
    END IF;
    FOR target IN SELECT DISTINCT value FROM unnest(build_ids) AS value WHERE value IS NOT NULL ORDER BY value LOOP
        PERFORM public.capture_build_edit(target);
    END LOOP;
    RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END;
$$;
""",
    r"""
CREATE OR REPLACE FUNCTION public.credit_creators(target_build_id bigint DEFAULT NULL)
RETURNS TABLE(build_id bigint, "position" smallint, creator_id integer, public_id uuid, account_id integer, published boolean, name text, role text)
LANGUAGE sql STABLE AS $$
    SELECT c.build_id, c.position, COALESCE(reviewed.id, matched.id), COALESCE(reviewed.public_id, matched.public_id),
        COALESCE(reviewed.account_id, matched.account_id),
        COALESCE(NOT reviewed.hidden, NOT matched.hidden AND i.is_public), c.name, c.role
    FROM public.build_credits c
    LEFT JOIN public.creators reviewed ON reviewed.id = c.creator_id
    LEFT JOIN public.account_identities i ON c.creator_id IS NULL AND c.creator_source = 'automatic'
        AND i.subject = c.subject AND i.provider = CASE c.kind
            WHEN 'discord' THEN 'discord'
            WHEN 'minecraft_java' THEN 'java'
            WHEN 'minecraft_bedrock' THEN 'bedrock'
        END
    LEFT JOIN public.creators matched ON matched.account_id = i.account_id
    WHERE (reviewed.id IS NOT NULL OR matched.id IS NOT NULL)
      AND (target_build_id IS NULL OR c.build_id = target_build_id);
$$;
""",
    r"""
CREATE OR REPLACE FUNCTION public.enqueue_build_change() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    target_build_id bigint;
    target_kind text;
    previous_kind text;
    build_exists boolean := true;
    build_deleted boolean := TG_TABLE_NAME = 'builds' AND TG_OP = 'DELETE';
BEGIN
    IF TG_TABLE_NAME = 'builds' THEN
        target_build_id := CASE WHEN TG_OP = 'DELETE' THEN OLD.id ELSE NEW.id END;
        target_kind := CASE WHEN TG_OP = 'DELETE' THEN OLD.category ELSE NEW.category END;
        IF TG_OP = 'UPDATE' THEN
            previous_kind := OLD.category;
        END IF;
    ELSE
        -- When the row is going away with its build, the build's own trigger queues the deletion.
        target_build_id := CASE WHEN TG_OP = 'DELETE' THEN OLD.build_id ELSE NEW.build_id END;
        SELECT category INTO target_kind FROM public.builds WHERE id = target_build_id;
        build_exists := FOUND;
    END IF;

    IF TG_TABLE_NAME = 'build_credits' THEN
        IF TG_OP <> 'DELETE' AND NEW.alias_id IS NOT NULL THEN
            PERFORM public.upsert_search_projection_request('metadata', 'creator:' || NEW.alias_id::text, 'upsert');
        END IF;
        IF TG_OP <> 'INSERT' AND OLD.alias_id IS NOT NULL THEN
            PERFORM public.upsert_search_projection_request('metadata', 'creator:' || OLD.alias_id::text, 'upsert');
        END IF;
    ELSIF TG_TABLE_NAME = 'builds' AND TG_OP = 'UPDATE' THEN
        IF NEW.submission_status IS DISTINCT FROM OLD.submission_status THEN
            PERFORM public.upsert_search_projection_request('metadata', 'creator:' || c.alias_id::text, 'upsert')
            FROM (SELECT DISTINCT alias_id FROM public.build_credits WHERE build_id = NEW.id AND alias_id IS NOT NULL ORDER BY alias_id) c;
        END IF;
    END IF;

    -- A change to a link elsewhere queues only the Discord sync.
    IF TG_TABLE_NAME NOT IN ('build_links', 'build_catalogue_entries') THEN
        PERFORM public.upsert_search_projection_request(
            'build', target_build_id::text, CASE WHEN build_deleted THEN 'delete' ELSE 'upsert' END
        );

        IF target_kind IN ('door', 'extender', 'entrance', 'utility', 'flying_machine') OR previous_kind IN ('door', 'extender', 'entrance', 'utility', 'flying_machine') THEN
            -- One item per build and kind; a build moving between kinds affects both. Deleted builds
            -- keep their ID, so the worker can still find the records they leave. As in the
            -- upsert_*_request functions, clearing the claim token keeps an older worker from
            -- acknowledging the new request.
            INSERT INTO public.record_recompute_queue
                (scope_key, build_kind, target, build_id, reasons, enqueued_at, available_at)
            SELECT kind || ':build:' || target_build_id, kind, 'build', target_build_id,
                '["source_change"]'::jsonb, now(), now()
            FROM (
                SELECT DISTINCT kind FROM unnest(ARRAY[target_kind, previous_kind]) AS kinds(kind)
                WHERE kind IN ('door', 'extender', 'entrance', 'utility', 'flying_machine')
            ) AS affected
            ORDER BY kind
            ON CONFLICT (scope_key) DO UPDATE
            SET enqueued_at = EXCLUDED.enqueued_at,
                available_at = EXCLUDED.available_at,
                attempts = 0,
                claimed_at = NULL,
                claim_token = NULL,
                last_error = NULL;
        END IF;
    END IF;

    IF build_deleted THEN
        PERFORM public.upsert_discord_sync_request('build', target_build_id::text, 'delete');
    ELSIF build_exists THEN
        PERFORM public.upsert_discord_sync_request('build', target_build_id::text, 'refresh');

        -- A review card embeds the build it is voting on, so a build change makes the
        -- session's cards stale too. Their posts are keyed by session, not by build, so
        -- the sessions have to be enqueued in their own right.
        PERFORM public.upsert_discord_sync_request('vote_session', bvs.vote_session_id::text, 'refresh')
        FROM public.build_vote_sessions bvs
        WHERE bvs.build_id = target_build_id;
    END IF;
    RETURN NULL;
END;
$$;
""",
    r"""
CREATE OR REPLACE FUNCTION public.enqueue_identity_credited_builds() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    PERFORM public.upsert_search_projection_request('build', credited.build_id::text, 'upsert')
    FROM (
        SELECT DISTINCT bc.build_id
        FROM public.build_credits bc
        JOIN (VALUES (OLD.provider, OLD.subject), (NEW.provider, NEW.subject)) AS changed(provider, subject)
            ON bc.subject = changed.subject
            AND bc.kind = CASE changed.provider
                WHEN 'discord' THEN 'discord'
                WHEN 'java' THEN 'minecraft_java'
                WHEN 'bedrock' THEN 'minecraft_bedrock'
            END
        ORDER BY bc.build_id
    ) AS credited;
    RETURN NULL;
END;
$$;
""",
    r"""
CREATE OR REPLACE FUNCTION public.enqueue_metadata_search_projection() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    target_id bigint;
    target_kind text;
    target_action text := 'upsert';
BEGIN
    target_kind := CASE TG_TABLE_NAME
        WHEN 'tag_definitions' THEN 'tag'
        WHEN 'tag_aliases' THEN 'tag'
        WHEN 'creator_aliases' THEN 'creator'
        WHEN 'versions' THEN 'version'
    END;
    IF TG_TABLE_NAME = 'tag_aliases' THEN
        target_id := CASE WHEN TG_OP = 'DELETE' THEN OLD.tag_id ELSE NEW.tag_id END;
    ELSE
        target_id := CASE WHEN TG_OP = 'DELETE' THEN OLD.id ELSE NEW.id END;
    END IF;
    IF TG_OP = 'DELETE' AND TG_TABLE_NAME <> 'tag_aliases' THEN
        target_action := 'delete';
    END IF;

    PERFORM public.upsert_search_projection_request(
        'metadata', target_kind || ':' || target_id::text, target_action
    );

    -- Builds show the names of their tags, creators, and versions, so their documents are stale too.
    IF TG_TABLE_NAME IN ('tag_definitions', 'tag_aliases') THEN
        PERFORM
            public.upsert_search_projection_request('build', assignment.build_id::text, 'upsert'),
            public.upsert_discord_sync_request('build', assignment.build_id::text, 'refresh')
        FROM public.build_tag_assignments assignment
        WHERE assignment.tag_id = target_id;
    ELSIF TG_TABLE_NAME = 'creator_aliases' THEN
        PERFORM public.upsert_search_projection_request('build', bc.build_id::text, 'upsert')
        FROM public.build_credits bc
        WHERE bc.alias_id = target_id;
    ELSIF TG_TABLE_NAME = 'versions' THEN
        PERFORM public.upsert_search_projection_request('build', bv.build_id::text, 'upsert')
        FROM public.build_versions bv
        WHERE bv.version_id = target_id;
    END IF;
    RETURN NULL;
END;
$$;
""",
)


def _digest(payload: object) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def _replace_json(old: str, new: str) -> None:
    """Replace a `"key": "value"` pair in stored JSON. Quotes inside stored text are escaped, so text never matches."""
    connection = op.get_bind()
    pair = {"old": old, "new": new}
    for table, column in _ANSWERS:
        connection.execute(
            sa.text(
                f'UPDATE {table} SET "{column}" = replace("{column}"::text, :old, :new)::jsonb '
                f'WHERE position(:old IN "{column}"::text) > 0'
            ),
            pair,
        )
    for table, key in _HASHED_PAYLOADS:
        rows = connection.execute(
            sa.text(
                f"SELECT {key}, payload, payload_sha256, replace(payload::text, :old, :new)::jsonb "
                f"FROM {table} WHERE position(:old IN payload::text) > 0"
            ),
            pair,
        ).all()
        for identifier, payload, digest, changed in rows:
            # A payload that already failed its check must keep failing it.
            connection.execute(
                sa.text(
                    f"UPDATE {table} SET payload = :payload, payload_sha256 = :digest WHERE {key} = :id"
                ).bindparams(sa.bindparam("payload", type_=postgresql.JSONB)),
                {
                    "payload": changed,
                    "digest": _digest(changed) if digest == _digest(payload) else digest,
                    "id": identifier,
                },
            )


def _triggers(state: str) -> None:
    for table in _QUIET:
        op.execute(f"ALTER TABLE {table} {state} TRIGGER USER")


def _rename_names(old: str, new: str, old_column: str, new_column: str) -> None:
    op.rename_table(old, new)
    op.execute(f"ALTER SEQUENCE {old}_id_seq RENAME TO {new}_id_seq")
    for constraint in _CONSTRAINTS:
        op.execute(f"ALTER TABLE {new} RENAME CONSTRAINT {old}_{constraint} TO {new}_{constraint}")
    op.execute(f"ALTER INDEX {old}_normalized_name_prefix_idx RENAME TO {new}_normalized_name_prefix_idx")
    for trigger in _TRIGGERS:
        op.execute(f"ALTER TRIGGER {old}_{trigger} ON {new} RENAME TO {new}_{trigger}")
    for table in ("build_credits", "creator_alias_claims"):
        op.alter_column(table, old_column, new_column_name=new_column)
        op.execute(f"ALTER TABLE {table} RENAME CONSTRAINT {table}_{old_column}_fkey TO {table}_{new_column}_fkey")
    op.execute(
        f"ALTER INDEX build_credits_{old_column.removesuffix('_id')}_idx "
        f"RENAME TO build_credits_{new_column.removesuffix('_id')}_idx"
    )


def _check_credits(kinds: str, attributions: str) -> None:
    op.create_check_constraint("build_credits_kind_valid", "build_credits", f"kind IN ({kinds})")
    op.create_check_constraint("build_credits_attribution_valid", "build_credits", f"attribution IN ({attributions})")


def _uncheck_credits() -> None:
    op.drop_constraint("build_credits_kind_valid", "build_credits", type_="check")
    op.drop_constraint("build_credits_attribution_valid", "build_credits", type_="check")


def upgrade() -> None:
    _rename_names("creator_aliases", "credited_names", "alias_id", "name_id")
    _uncheck_credits()
    _triggers("DISABLE")
    op.execute("""
        UPDATE build_credits SET kind = replace(kind, 'minecraft_', ''),
            attribution = CASE WHEN attribution IN ('confirmed', 'legacy') THEN 'explicit' ELSE attribution END
        WHERE kind LIKE 'minecraft\\_%' OR attribution IN ('confirmed', 'legacy')
    """)
    for platform in ("java", "bedrock"):
        _replace_json(f'"kind": "minecraft_{platform}"', f'"kind": "{platform}"')
    for attribution in ("confirmed", "legacy"):
        _replace_json(f'"attribution": "{attribution}"', '"attribution": "explicit"')
    _triggers("ENABLE")
    _check_credits("'name','discord','java','bedrock','unknown','common'", "'explicit','assumed_sender'")
    for function in _FUNCTIONS:
        op.execute(function)


def downgrade() -> None:
    _rename_names("credited_names", "creator_aliases", "name_id", "alias_id")
    _uncheck_credits()
    _triggers("DISABLE")
    op.execute("UPDATE build_credits SET kind = 'minecraft_' || kind WHERE kind IN ('java', 'bedrock')")
    for platform in ("java", "bedrock"):
        _replace_json(f'"kind": "{platform}"', f'"kind": "minecraft_{platform}"')
    _triggers("ENABLE")
    _check_credits(
        "'name','discord','minecraft_java','minecraft_bedrock','unknown','common'",
        "'explicit','assumed_sender','confirmed','legacy'",
    )
    for function in _PREVIOUS_FUNCTIONS:
        op.execute(function)
