"""Split the public creator from the account that signs in.

Revision ID: b7e4c19d52a0
Revises: 8a4f2d9be613
Create Date: 2027-01-02 09:00:00

Creators replace account_profiles and public_account_redirects, and build credits and collections
point at them. Stored answers nominate creators by public ID, so only the JSON key changes there.
Build history is immutable: older snapshots keep `account_id`, and redaction reads both.
"""

import hashlib
import json

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "b7e4c19d52a0"
down_revision = "8a4f2d9be613"
branch_labels = None
depends_on = None
# The previous release reads the tables and columns this replaces.
compatible_with_parent = False

# JSON columns that can hold a nominated credit.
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
# Nothing a reader sees changes, so skip history, search, queue and immutability triggers.
_QUIET = (
    "build_credits",
    "collection_entries",
    "submission_drafts",
    "submission_inference_runs",
    "submission_finalization_jobs",
    "submission_finalization_inputs",
    "build_vote_sessions",
)

_FUNCTIONS = (
    r"""
CREATE OR REPLACE FUNCTION public.account_creator_ids(target_account integer) RETURNS SETOF integer
    LANGUAGE sql STABLE
    AS $$
SELECT c.id FROM public.creators c WHERE c.account_id = target_account
UNION ALL
SELECT merged.id FROM public.creators c JOIN public.creators merged ON merged.merged_into_id = c.id
WHERE c.account_id = target_account;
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
CREATE OR REPLACE FUNCTION public.redact_build_history_credits(snapshot jsonb, target_account integer, known_credits jsonb)
    RETURNS jsonb
    LANGUAGE sql STABLE STRICT
    AS $$
WITH credits AS (
    SELECT credit, position,
        public.build_history_credit_names_account(credit, target_account)
        OR (
            COALESCE(credit->>'creator_id', credit->>'account_id') IS NULL
            AND credit->>'credit_id' IS NOT NULL
            AND known_credits @> jsonb_build_array(jsonb_build_array(credit->'credit_id', credit->'name'))
        ) AS redact
    FROM jsonb_array_elements(snapshot->'credits') WITH ORDINALITY AS item(credit, position)
), sections AS (
    SELECT 'credits' AS key, jsonb_agg(
        CASE WHEN redact THEN jsonb_build_object('name', 'Deleted account', 'kind', 'name', 'role', credit->'role')
             WHEN credit->'proposed_account_id' = to_jsonb(target_account)
                 OR (credit->>'proposed_creator_id')::integer IN (SELECT public.account_creator_ids(target_account))
             THEN credit - 'proposed_account_id' - 'proposed_creator_id'
             ELSE credit END ORDER BY position
    ) AS value
    FROM credits
    UNION ALL
    SELECT 'creators', jsonb_agg(
        CASE WHEN creator->'account_id' = to_jsonb(target_account)
                 OR (creator->>'creator_id')::integer IN (SELECT public.account_creator_ids(target_account)) OR (
                COALESCE(creator->>'creator_id', creator->>'account_id') IS NULL AND EXISTS (
                    SELECT 1 FROM credits
                    WHERE redact AND credit->>'alias_id' = creator->>'alias_id'
                )
             )
             THEN '{"name": "Deleted account"}'::jsonb
             ELSE creator END ORDER BY position
    )
    FROM jsonb_array_elements(snapshot->'creators') WITH ORDINALITY AS item(creator, position)
)
SELECT snapshot || COALESCE(jsonb_object_agg(key, value) FILTER (WHERE value IS NOT NULL), '{}'::jsonb)
FROM sections;
$$;
""",
    r"""
CREATE OR REPLACE FUNCTION public.record_submission_decision() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    target_revision bigint;
    decided_status integer;
BEGIN
    IF TG_TABLE_NAME = 'vote_sessions' THEN
        IF NEW.result IN ('denied', 'cancelled') THEN
            UPDATE public.build_submissions SET decision = CASE NEW.result WHEN 'denied' THEN 'rejected' ELSE 'cancelled' END
            WHERE edit_vote_id = NEW.id AND decision = 'pending';
        END IF;
    ELSE
        SELECT build_revision, (snapshot #>> '{build,submission_status}')::integer
        INTO target_revision, decided_status FROM public.build_history_states WHERE id = NEW.after_state_id;
        IF NEW.operation = 'create' THEN
            INSERT INTO public.build_submissions (build_id, submitter_account_id, content)
            SELECT b.id, b.submitter_account_id, jsonb_build_object('spec', jsonb_build_object(
                'category', b.category, 'display_name', b.display_name, 'description', b.description,
                'version_spec', b.version_spec, 'dimensions', jsonb_build_array(b.width, b.height, b.depth)))
            FROM public.builds b WHERE b.id = NEW.build_id AND b.submitter_account_id IS NOT NULL
            ON CONFLICT (build_id) WHERE edit_vote_id IS NULL DO NOTHING;
        END IF;
        IF NEW.source = 'build_edit_vote' AND NEW.correlation_kind = 'vote_session' THEN
            UPDATE public.build_submissions SET decision = 'approved', decided_revision = target_revision
            WHERE edit_vote_id = NEW.correlation_id::bigint AND decision = 'pending';
        END IF;
        IF NEW.before_state_id IS NOT NULL THEN
            UPDATE public.build_submissions SET decision = 'stale'
            WHERE build_id = NEW.build_id AND edit_vote_id IS NOT NULL AND decision = 'pending'
                AND base_revision IS DISTINCT FROM target_revision;
            UPDATE public.vote_sessions v SET status = 'closed', result = 'cancelled'
            FROM public.build_vote_sessions t
            WHERE v.id = t.vote_session_id AND t.build_id = NEW.build_id AND v.status = 'open'
                AND coalesce(t.proposal_revision, t.reviewed_revision) IS DISTINCT FROM target_revision;
        END IF;
        IF NEW.operation = 'delete' THEN
            UPDATE public.build_submissions SET decision = 'cancelled'
            WHERE build_id = NEW.build_id AND edit_vote_id IS NULL AND decision IN ('pending', 'changes_requested');
        ELSIF decided_status = 0 AND NEW.before_state_id IS NOT NULL AND NOT EXISTS (
            -- Requested changes wait for the author: an edit by staff or Squid does not answer them.
            SELECT 1 FROM public.build_submissions s JOIN public.builds b ON b.id = s.build_id
            WHERE s.build_id = NEW.build_id AND s.edit_vote_id IS NULL AND s.decision = 'changes_requested'
                AND (NEW.actor_account_id IS NULL OR (
                    NEW.actor_account_id IS DISTINCT FROM s.submitter_account_id
                    AND NEW.actor_account_id IS DISTINCT FROM b.submitter_account_id
                    AND NOT EXISTS (SELECT 1 FROM public.credit_creators(NEW.build_id) c
                        WHERE c.account_id = NEW.actor_account_id AND c.role = 'creator')))
        ) THEN
            UPDATE public.build_submissions SET decision = 'pending', decided_revision = NULL
            WHERE build_id = NEW.build_id AND edit_vote_id IS NULL;
            PERFORM public.publish_domain_event('build.review_requested', 1::smallint, 'build', NEW.build_id, jsonb_build_object('revision', target_revision));
        ELSIF decided_status IN (1, 2) THEN
            UPDATE public.build_submissions SET decision = CASE decided_status WHEN 1 THEN 'approved' ELSE 'rejected' END,
                decided_revision = target_revision
            WHERE build_id = NEW.build_id AND edit_vote_id IS NULL AND decision IN ('pending', 'changes_requested');
        END IF;
    END IF;
    RETURN NULL;
END;
$$;
""",
)

_PREVIOUS_FUNCTIONS = (
    r"""
CREATE OR REPLACE FUNCTION public.build_credit_accounts(target_build_id bigint DEFAULT NULL)
RETURNS TABLE(build_id bigint, "position" smallint, account_id integer, name text, role text)
LANGUAGE sql STABLE AS $$
    SELECT c.build_id, c.position, coalesce(c.account_id, i.account_id), c.name, c.role
    FROM public.build_credits c
    LEFT JOIN public.account_identities i ON c.account_source = 'automatic' AND i.subject = c.subject AND i.provider = CASE c.kind
        WHEN 'discord' THEN 'discord'
        WHEN 'minecraft_java' THEN 'java'
        WHEN 'minecraft_bedrock' THEN 'bedrock'
    END
    WHERE (target_build_id IS NULL OR c.build_id = target_build_id)
      AND coalesce(c.account_id, i.account_id) IS NOT NULL;
$$;
""",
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
    'creators', COALESCE((SELECT jsonb_agg(jsonb_build_object('alias_id', a.id, 'name', a.name, 'account_id', c.account_id) ORDER BY a.id) FROM public.build_credits c JOIN public.creator_aliases a ON a.id = c.alias_id WHERE c.build_id = b.id), '[]'::jsonb),
    'credits', COALESCE((SELECT jsonb_agg(jsonb_build_object('credit_id', c.id, 'account_id', c.account_id, 'account_source', c.account_source, 'proposed_account_id', c.proposed_account_id, 'kind', c.kind, 'name', c.name, 'username', c.username, 'subject', c.subject, 'role', c.role, 'display_role', c.display_role, 'attribution', c.attribution, 'source_message_id', c.source_message_id, 'alias_id', c.alias_id) ORDER BY c.position) FROM public.build_credits c WHERE c.build_id = b.id), '[]'::jsonb),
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
SELECT COALESCE(credit->'account_id' = to_jsonb(target_account), false) OR EXISTS (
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
CREATE OR REPLACE FUNCTION public.redact_build_history_credits(snapshot jsonb, target_account integer, known_credits jsonb)
    RETURNS jsonb
    LANGUAGE sql STABLE STRICT
    AS $$
WITH credits AS (
    SELECT credit, position,
        public.build_history_credit_names_account(credit, target_account)
        OR (
            credit->>'account_id' IS NULL
            AND credit->>'credit_id' IS NOT NULL
            AND known_credits @> jsonb_build_array(jsonb_build_array(credit->'credit_id', credit->'name'))
        ) AS redact
    FROM jsonb_array_elements(snapshot->'credits') WITH ORDINALITY AS item(credit, position)
), sections AS (
    SELECT 'credits' AS key, jsonb_agg(
        CASE WHEN redact THEN jsonb_build_object('name', 'Deleted account', 'kind', 'name', 'role', credit->'role')
             WHEN credit->'proposed_account_id' = to_jsonb(target_account) THEN credit - 'proposed_account_id'
             ELSE credit END ORDER BY position
    ) AS value
    FROM credits
    UNION ALL
    SELECT 'creators', jsonb_agg(
        CASE WHEN creator->'account_id' = to_jsonb(target_account) OR (
                creator->>'account_id' IS NULL AND EXISTS (
                    SELECT 1 FROM credits
                    WHERE redact AND credit->>'alias_id' = creator->>'alias_id'
                )
             )
             THEN '{"name": "Deleted account"}'::jsonb
             ELSE creator END ORDER BY position
    )
    FROM jsonb_array_elements(snapshot->'creators') WITH ORDINALITY AS item(creator, position)
)
SELECT snapshot || COALESCE(jsonb_object_agg(key, value) FILTER (WHERE value IS NOT NULL), '{}'::jsonb)
FROM sections;
$$;
""",
    r"""
CREATE OR REPLACE FUNCTION public.record_submission_decision() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    target_revision bigint;
    decided_status integer;
BEGIN
    IF TG_TABLE_NAME = 'vote_sessions' THEN
        IF NEW.result IN ('denied', 'cancelled') THEN
            UPDATE public.build_submissions SET decision = CASE NEW.result WHEN 'denied' THEN 'rejected' ELSE 'cancelled' END
            WHERE edit_vote_id = NEW.id AND decision = 'pending';
        END IF;
    ELSE
        SELECT build_revision, (snapshot #>> '{build,submission_status}')::integer
        INTO target_revision, decided_status FROM public.build_history_states WHERE id = NEW.after_state_id;
        IF NEW.operation = 'create' THEN
            INSERT INTO public.build_submissions (build_id, submitter_account_id, content)
            SELECT b.id, b.submitter_account_id, jsonb_build_object('spec', jsonb_build_object(
                'category', b.category, 'display_name', b.display_name, 'description', b.description,
                'version_spec', b.version_spec, 'dimensions', jsonb_build_array(b.width, b.height, b.depth)))
            FROM public.builds b WHERE b.id = NEW.build_id AND b.submitter_account_id IS NOT NULL
            ON CONFLICT (build_id) WHERE edit_vote_id IS NULL DO NOTHING;
        END IF;
        IF NEW.source = 'build_edit_vote' AND NEW.correlation_kind = 'vote_session' THEN
            UPDATE public.build_submissions SET decision = 'approved', decided_revision = target_revision
            WHERE edit_vote_id = NEW.correlation_id::bigint AND decision = 'pending';
        END IF;
        IF NEW.before_state_id IS NOT NULL THEN
            UPDATE public.build_submissions SET decision = 'stale'
            WHERE build_id = NEW.build_id AND edit_vote_id IS NOT NULL AND decision = 'pending'
                AND base_revision IS DISTINCT FROM target_revision;
            UPDATE public.vote_sessions v SET status = 'closed', result = 'cancelled'
            FROM public.build_vote_sessions t
            WHERE v.id = t.vote_session_id AND t.build_id = NEW.build_id AND v.status = 'open'
                AND coalesce(t.proposal_revision, t.reviewed_revision) IS DISTINCT FROM target_revision;
        END IF;
        IF NEW.operation = 'delete' THEN
            UPDATE public.build_submissions SET decision = 'cancelled'
            WHERE build_id = NEW.build_id AND edit_vote_id IS NULL AND decision IN ('pending', 'changes_requested');
        ELSIF decided_status = 0 AND NEW.before_state_id IS NOT NULL AND NOT EXISTS (
            -- Requested changes wait for the author: an edit by staff or Squid does not answer them.
            SELECT 1 FROM public.build_submissions s JOIN public.builds b ON b.id = s.build_id
            WHERE s.build_id = NEW.build_id AND s.edit_vote_id IS NULL AND s.decision = 'changes_requested'
                AND (NEW.actor_account_id IS NULL OR (
                    NEW.actor_account_id IS DISTINCT FROM s.submitter_account_id
                    AND NEW.actor_account_id IS DISTINCT FROM b.submitter_account_id
                    AND NOT EXISTS (SELECT 1 FROM public.build_credit_accounts(NEW.build_id) c
                        WHERE c.account_id = NEW.actor_account_id AND c.role = 'creator')))
        ) THEN
            UPDATE public.build_submissions SET decision = 'pending', decided_revision = NULL
            WHERE build_id = NEW.build_id AND edit_vote_id IS NULL;
            PERFORM public.publish_domain_event('build.review_requested', 1::smallint, 'build', NEW.build_id, jsonb_build_object('revision', target_revision));
        ELSIF decided_status IN (1, 2) THEN
            UPDATE public.build_submissions SET decision = CASE decided_status WHEN 1 THEN 'approved' ELSE 'rejected' END,
                decided_revision = target_revision
            WHERE build_id = NEW.build_id AND edit_vote_id IS NULL AND decision IN ('pending', 'changes_requested');
        END IF;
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


def _rename_key(old: str, new: str) -> None:
    """Rename a JSON object key wherever it appears. Quotes inside stored text are escaped, so text never matches."""
    connection = op.get_bind()
    keys = {"old": f'"{old}": ', "new": f'"{new}": '}
    for table, column in _ANSWERS:
        connection.execute(
            sa.text(
                f'UPDATE {table} SET "{column}" = replace("{column}"::text, :old, :new)::jsonb '
                f'WHERE position(:old IN "{column}"::text) > 0'
            ),
            keys,
        )
    for table, key in _HASHED_PAYLOADS:
        rows = connection.execute(
            sa.text(
                f"SELECT {key}, payload, payload_sha256, replace(payload::text, :old, :new)::jsonb "
                f"FROM {table} WHERE position(:old IN payload::text) > 0"
            ),
            keys,
        ).all()
        for identifier, payload, digest, renamed in rows:
            # A payload that already failed its check must keep failing it.
            connection.execute(
                sa.text(
                    f"UPDATE {table} SET payload = :payload, payload_sha256 = :digest WHERE {key} = :id"
                ).bindparams(sa.bindparam("payload", type_=postgresql.JSONB)),
                {
                    "payload": renamed,
                    "digest": _digest(renamed) if digest == _digest(payload) else digest,
                    "id": identifier,
                },
            )


def _triggers(state: str) -> None:
    for table in _QUIET:
        op.execute(f"ALTER TABLE {table} {state} TRIGGER USER")


def upgrade() -> None:
    op.create_unique_constraint("accounts_id_public_account_id_key", "accounts", ["id", "public_account_id"])
    op.create_table(
        "creators",
        sa.Column("id", sa.Integer(), sa.Identity(start=1_000_001), nullable=False),
        sa.Column("public_id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=True),
        sa.Column(
            "merged_into_id",
            sa.Integer(),
            nullable=True,
            comment="The creator this one was merged into, which is never itself merged.",
        ),
        sa.Column(
            "display_name",
            sa.Text(),
            nullable=True,
            comment="Public display name, independent of the names printed on builds.",
        ),
        sa.Column("bio", sa.Text(), nullable=True),
        sa.Column("pronouns", sa.Text(), nullable=True),
        sa.Column(
            "links",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
            comment="Published links, stored as a JSON array. Replace the tuple when editing links.",
        ),
        sa.Column(
            "hidden",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
            comment="Whether to hide the page. Names printed on builds stay, without leading to the creator.",
        ),
        sa.Column(
            "avatar_identity_id",
            sa.BigInteger(),
            nullable=True,
            comment="Linked identity used for the avatar. Unlinking it clears this choice; writes check account ownership.",
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("merged_into_id <> id", name="creators_not_merged_into_itself"),
        sa.CheckConstraint("account_id IS NULL OR merged_into_id IS NULL", name="creators_merged_has_no_account"),
        sa.CheckConstraint(
            "display_name IS NULL OR char_length(display_name) BETWEEN 1 AND 64", name="creators_display_name_length"
        ),
        sa.CheckConstraint(
            "display_name IS NULL OR display_name = btrim(display_name)", name="creators_display_name_trimmed"
        ),
        sa.CheckConstraint("bio IS NULL OR char_length(bio) BETWEEN 1 AND 500", name="creators_bio_length"),
        sa.CheckConstraint(
            "pronouns IS NULL OR char_length(pronouns) BETWEEN 1 AND 40", name="creators_pronouns_length"
        ),
        sa.CheckConstraint(
            "jsonb_typeof(links) = 'array' AND jsonb_array_length(links) <= 10", name="creators_links_shape"
        ),
        sa.ForeignKeyConstraint(
            ["account_id", "public_id"],
            ["accounts.id", "accounts.public_account_id"],
            name="creators_account_fkey",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["merged_into_id"], ["creators.id"], name="creators_merged_into_id_fkey", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["avatar_identity_id"],
            ["account_identities.id"],
            name="creators_avatar_identity_id_fkey",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("public_id", name="creators_public_id_key"),
        sa.UniqueConstraint("account_id", name="creators_account_id_key"),
        comment="A public person: their page and what it shows.\n\nEvery account has one until it is deleted, with the account's own public ID. "
        "A creator without an account was merged\ninto another, and keeps its row so that old links lead to the survivor.",
    )
    op.create_index("creators_avatar_identity_idx", "creators", ["avatar_identity_id"])
    op.create_index("creators_merged_into_idx", "creators", ["merged_into_id"])
    # A deleted account has no page, and neither do the IDs that led to it.
    op.execute("""
        INSERT INTO creators (public_id, account_id, display_name, bio, pronouns, links, hidden, avatar_identity_id,
            created_at, updated_at)
        SELECT a.public_account_id, a.id, p.display_name, p.bio, p.pronouns, COALESCE(p.links, '[]'::jsonb),
            COALESCE(p.hidden, false), p.avatar_identity_id, COALESCE(p.created_at, a.created_at),
            COALESCE(p.updated_at, a.created_at)
        FROM accounts a LEFT JOIN account_profiles p ON p.account_id = a.id
        WHERE a.deleted_at IS NULL ORDER BY a.id
    """)
    op.execute("""
        INSERT INTO creators (public_id, merged_into_id)
        SELECT r.retired_public_account_id, c.id
        FROM public_account_redirects r JOIN creators c ON c.account_id = r.target_account_id
    """)
    _triggers("DISABLE")

    op.drop_constraint("build_credits_no_one_reference", "build_credits", type_="check")
    op.drop_constraint("build_credits_account_source_check", "build_credits", type_="check")
    op.alter_column("build_credits", "account_source", new_column_name="creator_source")
    op.add_column(
        "build_credits",
        sa.Column(
            "creator_id",
            sa.Integer(),
            nullable=True,
            comment="The creator staff gave this credit to. Without one, `credit_creators` matches linked identities.",
        ),
    )
    op.add_column("build_credits", sa.Column("proposed_creator_id", sa.Integer(), nullable=True))
    op.execute("""
        UPDATE build_credits b SET
            creator_id = (SELECT c.id FROM creators c WHERE c.account_id = b.account_id),
            proposed_creator_id = (SELECT c.id FROM creators c WHERE c.account_id = b.proposed_account_id),
            -- Like a conflict, a reviewed credit without a creator belongs to nobody.
            creator_source = CASE creator_source WHEN 'conflict' THEN 'reviewed' ELSE creator_source END
        WHERE account_id IS NOT NULL OR proposed_account_id IS NOT NULL OR creator_source = 'conflict'
    """)
    op.drop_column("build_credits", "account_id")
    op.drop_column("build_credits", "proposed_account_id")
    op.create_check_constraint(
        "build_credits_creator_source_check", "build_credits", "creator_source IN ('automatic', 'reviewed')"
    )
    op.create_check_constraint(
        "build_credits_no_one_reference",
        "build_credits",
        "kind NOT IN ('unknown', 'common') OR (subject IS NULL AND username IS NULL AND alias_id IS NULL"
        " AND creator_id IS NULL AND proposed_creator_id IS NULL)",
    )
    for column in ("creator_id", "proposed_creator_id"):
        op.create_foreign_key(
            f"build_credits_{column}_fkey", "build_credits", "creators", [column], ["id"], ondelete="SET NULL"
        )
        op.create_index(f"ix_build_credits_{column}", "build_credits", [column])

    op.drop_constraint("collection_entries_creator_id_fkey", "collection_entries", type_="foreignkey")
    op.execute("""
        DELETE FROM collection_entries e USING accounts a WHERE a.id = e.creator_id AND a.deleted_at IS NOT NULL
    """)
    op.execute("UPDATE collection_entries e SET creator_id = c.id FROM creators c WHERE c.account_id = e.creator_id")
    op.create_foreign_key(
        "collection_entries_creator_id_fkey",
        "collection_entries",
        "creators",
        ["creator_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.execute("""
        UPDATE creator_alias_claims claim SET selected_credits = (
            SELECT jsonb_object_agg(item.key, item.value - 'account_id' || jsonb_build_object('creator_id', c.id))
            FROM jsonb_each(claim.selected_credits) item
            LEFT JOIN creators c ON c.account_id = (item.value->>'account_id')::integer
        ) WHERE selected_credits <> '{}'::jsonb
    """)
    _rename_key("proposed_account_id", "proposed_creator_id")
    _triggers("ENABLE")

    op.drop_table("account_profiles")
    op.drop_table("public_account_redirects")
    for function in _FUNCTIONS:
        op.execute(function)
    op.execute("DROP FUNCTION public.build_credit_accounts(bigint)")


def downgrade() -> None:
    op.create_table(
        "account_profiles",
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("display_name", sa.Text(), nullable=True),
        sa.Column("bio", sa.Text(), nullable=True),
        sa.Column("pronouns", sa.Text(), nullable=True),
        sa.Column(
            "links", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False
        ),
        sa.Column("hidden", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("avatar_identity_id", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "display_name IS NULL OR char_length(display_name) BETWEEN 1 AND 64",
            name="account_profiles_display_name_length",
        ),
        sa.CheckConstraint(
            "display_name IS NULL OR display_name = btrim(display_name)", name="account_profiles_display_name_trimmed"
        ),
        sa.CheckConstraint("bio IS NULL OR char_length(bio) BETWEEN 1 AND 500", name="account_profiles_bio_length"),
        sa.CheckConstraint(
            "pronouns IS NULL OR char_length(pronouns) BETWEEN 1 AND 40", name="account_profiles_pronouns_length"
        ),
        sa.CheckConstraint(
            "jsonb_typeof(links) = 'array' AND jsonb_array_length(links) <= 10", name="account_profiles_links_shape"
        ),
        sa.ForeignKeyConstraint(
            ["account_id"], ["accounts.id"], name="account_profiles_account_id_fkey", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["avatar_identity_id"],
            ["account_identities.id"],
            name="account_profiles_avatar_identity_id_fkey",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("account_id"),
    )
    op.create_index("account_profiles_avatar_identity_idx", "account_profiles", ["avatar_identity_id"])
    op.create_table(
        "public_account_redirects",
        sa.Column("retired_public_account_id", sa.UUID(), nullable=False),
        sa.Column("target_account_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["target_account_id"],
            ["accounts.id"],
            name="public_account_redirects_target_account_id_fkey",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("retired_public_account_id"),
        comment="Permanent redirect from a merged public creator identifier.",
    )
    op.create_index("public_account_redirects_target_idx", "public_account_redirects", ["target_account_id"])
    op.execute("""
        INSERT INTO account_profiles (account_id, display_name, bio, pronouns, links, hidden, avatar_identity_id,
            created_at, updated_at)
        SELECT account_id, display_name, bio, pronouns, links, hidden, avatar_identity_id, created_at, updated_at
        FROM creators WHERE account_id IS NOT NULL
    """)
    op.execute("""
        INSERT INTO public_account_redirects (retired_public_account_id, target_account_id, created_at)
        SELECT r.public_id, c.account_id, r.created_at FROM creators r JOIN creators c ON c.id = r.merged_into_id
    """)
    _triggers("DISABLE")
    _rename_key("proposed_creator_id", "proposed_account_id")
    op.execute("""
        UPDATE creator_alias_claims claim SET selected_credits = (
            SELECT jsonb_object_agg(item.key, item.value - 'creator_id' || jsonb_build_object('account_id', c.account_id))
            FROM jsonb_each(claim.selected_credits) item
            LEFT JOIN creators c ON c.id = (item.value->>'creator_id')::integer
        ) WHERE selected_credits <> '{}'::jsonb
    """)
    op.drop_constraint("collection_entries_creator_id_fkey", "collection_entries", type_="foreignkey")
    op.execute("UPDATE collection_entries e SET creator_id = c.account_id FROM creators c WHERE c.id = e.creator_id")
    op.create_foreign_key(
        "collection_entries_creator_id_fkey",
        "collection_entries",
        "accounts",
        ["creator_id"],
        ["id"],
        ondelete="CASCADE",
    )

    op.drop_constraint("build_credits_no_one_reference", "build_credits", type_="check")
    op.drop_constraint("build_credits_creator_source_check", "build_credits", type_="check")
    op.alter_column("build_credits", "creator_source", new_column_name="account_source")
    op.add_column("build_credits", sa.Column("account_id", sa.Integer(), nullable=True))
    op.add_column("build_credits", sa.Column("proposed_account_id", sa.Integer(), nullable=True))
    op.execute("""
        UPDATE build_credits b SET
            account_id = (SELECT c.account_id FROM creators c WHERE c.id = b.creator_id),
            proposed_account_id = (SELECT c.account_id FROM creators c WHERE c.id = b.proposed_creator_id)
        WHERE creator_id IS NOT NULL OR proposed_creator_id IS NOT NULL
    """)
    op.drop_column("build_credits", "creator_id")
    op.drop_column("build_credits", "proposed_creator_id")
    op.create_check_constraint(
        "build_credits_account_source_check",
        "build_credits",
        "account_source IN ('automatic', 'reviewed', 'conflict')",
    )
    op.create_check_constraint(
        "build_credits_no_one_reference",
        "build_credits",
        "kind NOT IN ('unknown', 'common') OR (subject IS NULL AND username IS NULL AND alias_id IS NULL"
        " AND account_id IS NULL AND proposed_account_id IS NULL)",
    )
    for column in ("account_id", "proposed_account_id"):
        op.create_foreign_key(
            f"build_credits_{column}_fkey", "build_credits", "accounts", [column], ["id"], ondelete="SET NULL"
        )
        op.create_index(f"ix_build_credits_{column}", "build_credits", [column])
    _triggers("ENABLE")

    for function in _PREVIOUS_FUNCTIONS:
        op.execute(function)
    op.execute("DROP FUNCTION public.credit_creators(bigint)")
    op.execute("DROP FUNCTION public.account_creator_ids(integer)")
    op.drop_table("creators")
    op.drop_constraint("accounts_id_public_account_id_key", "accounts", type_="unique")
