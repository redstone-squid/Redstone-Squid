"""Store build kinds in lowercase.

Builds, reports and tag rules said `Door` where records, drafts and search said `door`. Edit history
is immutable and keeps its capitalised form, so new snapshots write that form too.

Revision ID: 9d2e5b7f40a6
Revises: 4f6a9c2be815
Create Date: 2026-12-30 08:00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "9d2e5b7f40a6"
down_revision: str | Sequence[str] | None = "4f6a9c2be815"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# Set to True only if the previous release can still read and write this schema.
compatible_with_parent = False

_COLUMNS = (("builds", "category"), ("catalogue_reports", "category"), ("tag_applicabilities", "build_kind"))
_KINDS = ("door", "extender", "utility", "entrance", "other")


def upgrade() -> None:
    _rewrite("lower", _KINDS)
    for function in _FUNCTIONS:
        op.execute(function.replace(":", "\\:"))


def downgrade() -> None:
    _rewrite("initcap", tuple(kind.capitalize() for kind in _KINDS))
    snapshot, subtype, change = _FUNCTIONS
    op.execute(snapshot.replace("initcap(b.category)", "b.category").replace(":", "\\:"))
    for kind in _KINDS:
        subtype = subtype.replace(f"'{kind}'", f"'{kind.capitalize()}'")
    op.execute(subtype.replace(":", "\\:"))
    op.execute(
        change.replace(
            "CASE WHEN TG_OP = 'DELETE' THEN OLD.category ELSE NEW.category END;",
            "lower(CASE WHEN TG_OP = 'DELETE' THEN OLD.category ELSE NEW.category END);",
        )
        .replace("previous_kind := OLD.category", "previous_kind := lower(OLD.category)")
        .replace("SELECT category INTO", "SELECT lower(category) INTO")
        .replace(":", "\\:")
    )


def _rewrite(function: str, kinds: Sequence[str]) -> None:
    op.drop_constraint("builds_category_check", "builds", type_="check")
    for table, column in _COLUMNS:
        # The kinds only change spelling, so nothing needs a new revision, search document or record run.
        op.execute(f"ALTER TABLE public.{table} DISABLE TRIGGER USER")
        op.execute(f"UPDATE public.{table} SET {column} = {function}({column}) WHERE {column} IS NOT NULL")
        op.execute(f"ALTER TABLE public.{table} ENABLE TRIGGER USER")
    allowed = ", ".join(f"'{kind}'" for kind in kinds)
    op.create_check_constraint("builds_category_check", "builds", f"category IN ({allowed})")


_FUNCTIONS = (
    """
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
    )), 'retained_media_ids', b.retained_media_ids, 'width', COALESCE(b.width, (s.example #>> '{size,dimensions,0}')::integer), 'height', COALESCE(b.height, (s.example #>> '{size,dimensions,1}')::integer), 'depth', COALESCE(b.depth, (s.example #>> '{size,dimensions,2}')::integer), 'reported_volume', COALESCE(b.reported_volume, (s.example #>> '{size,reported_volume}')::bigint), 'reported_volume_approximate', b.reported_volume_approximate OR COALESCE((s.example #>> '{size,reported_volume_approximate}')::boolean, false), 'dimensions_approximate', b.dimensions_approximate OR COALESCE((s.example #>> '{size,dimensions_approximate}')::boolean, false), 'completion_time', b.completion_time, 'submission_time', b.submission_time, 'category', initcap(b.category), 'ai_generated', b.ai_generated, 'record_eligible', b.record_eligible, 'release_declaration', b.release_declaration, 'version_spec', b.version_spec, 'timing_convention', b.timing_convention, 'completion_at', b.completion_at, 'completion_evidence', b.completion_evidence, 'description', b.description, 'submitter_account_id', b.submitter_account_id, 'display_name', b.display_name, 'server_address', b.server_address, 'server_coordinates', b.server_coordinates, 'server_command', b.server_command, 'source_submission_draft_id', b.source_submission_draft_id, 'sponsor_installation_id', b.sponsor_installation_id, 'sponsor_display_name', b.sponsor_display_name, 'sponsor_address', b.sponsor_address, 'sponsor_description', b.sponsor_description, 'sponsor_website_url', b.sponsor_website_url, 'predecessor_id', b.predecessor_id, 'iteration_note', b.iteration_note),
    'doors', (SELECT jsonb_build_object('orientation', d.orientation, 'door_width', COALESCE(d.door_width, (s.example #>> '{door_dimensions,0}')::integer), 'door_height', COALESCE(d.door_height, (s.example #>> '{door_dimensions,1}')::integer), 'door_depth', COALESCE(d.door_depth, (s.example #>> '{door_dimensions,2}')::integer), 'expansion', d.scaling -> 'formulas', 'normal_opening_time', COALESCE(d.opening_time, (s.example ->> 'normal_opening_time')::bigint), 'normal_closing_time', COALESCE(d.closing_time, (s.example ->> 'normal_closing_time')::bigint), 'visible_opening_time', COALESCE(d.opening_visible_time, (s.example ->> 'visible_opening_time')::bigint), 'visible_closing_time', COALESCE(d.closing_visible_time, (s.example ->> 'visible_closing_time')::bigint), 'opening_reset_time', COALESCE(d.opening_reset_time, (s.example ->> 'opening_reset_time')::bigint), 'closing_reset_time', COALESCE(d.closing_reset_time, (s.example ->> 'closing_reset_time')::bigint), 'normal_opening_time_approximate', d.opening_time_approximate OR COALESCE((s.example ->> 'normal_opening_time_approximate')::boolean, false), 'normal_closing_time_approximate', d.closing_time_approximate OR COALESCE((s.example ->> 'normal_closing_time_approximate')::boolean, false), 'visible_opening_time_approximate', d.opening_visible_time_approximate OR COALESCE((s.example ->> 'visible_opening_time_approximate')::boolean, false), 'visible_closing_time_approximate', d.closing_visible_time_approximate OR COALESCE((s.example ->> 'visible_closing_time_approximate')::boolean, false), 'opening_reset_time_approximate', d.opening_reset_time_approximate OR COALESCE((s.example ->> 'opening_reset_time_approximate')::boolean, false), 'closing_reset_time_approximate', d.closing_reset_time_approximate OR COALESCE((s.example ->> 'closing_reset_time_approximate')::boolean, false)) || jsonb_strip_nulls(jsonb_build_object('tile', d.scaling -> 'tile')) FROM (SELECT e.*, door.orientation, door.scaling FROM public.entrances e JOIN public.doors door USING (build_id)) d WHERE d.build_id = b.id),
    'extenders', (SELECT jsonb_build_object('orientation', d.orientation, 'extension_length', d.extension_length, 'extender_type', d.extender_type, 'extension_time', d.extension_time, 'retraction_time', d.retraction_time, 'extension_reset_time', d.extension_reset_time, 'retraction_reset_time', d.retraction_reset_time, 'extension_time_approximate', d.extension_time_approximate, 'retraction_time_approximate', d.retraction_time_approximate, 'extension_reset_time_approximate', d.extension_reset_time_approximate, 'retraction_reset_time_approximate', d.retraction_reset_time_approximate) FROM public.extenders d WHERE d.build_id = b.id),
    'creators', COALESCE((SELECT jsonb_agg(jsonb_build_object('alias_id', a.id, 'name', a.name, 'account_id', c.account_id) ORDER BY a.id) FROM public.build_credits c JOIN public.creator_aliases a ON a.id = c.alias_id WHERE c.build_id = b.id), '[]'::jsonb),
    'credits', COALESCE((SELECT jsonb_agg(jsonb_build_object('credit_id', c.id, 'account_id', c.account_id, 'account_source', c.account_source, 'proposed_account_id', c.proposed_account_id, 'kind', c.kind, 'name', c.name, 'username', c.username, 'subject', c.subject, 'role', c.role, 'display_role', c.display_role, 'attribution', c.attribution, 'source_message_id', c.source_message_id, 'alias_id', c.alias_id) ORDER BY c.position) FROM public.build_credits c WHERE c.build_id = b.id), '[]'::jsonb),
    'versions', COALESCE((SELECT jsonb_agg(jsonb_build_object('id', v.id, 'edition', v.edition, 'label', v.label, 'data_version', v.data_version) ORDER BY v.id) FROM public.build_versions bv JOIN public.versions v ON v.id = bv.version_id WHERE bv.build_id = b.id), '[]'::jsonb),
    'tags', COALESCE((SELECT jsonb_agg(jsonb_build_object('tag_id', r.tag_id, 'value_type', r.value_type, 'numeric_value', r.numeric_value::text, 'text_value', r.text_value, 'boolean_value', r.boolean_value, 'display_unit_key', r.display_unit_key, 'display_order', r.display_order, 'evidence', r.evidence, 'origin', r.origin, 'definition_revision', r.definition_revision, 'inherited_from', r.inherited_from, 'created_by_account_id', r.created_by_account_id) ORDER BY r.tag_id) FROM public.build_tag_assignments r  WHERE r.build_id = b.id), '[]'::jsonb),
    'links', COALESCE((SELECT jsonb_agg(jsonb_build_object('url', r.url, 'media_type', r.media_type) ORDER BY r.media_type, r.url) FROM public.build_links r  WHERE r.build_id = b.id), '[]'::jsonb),
    'source_messages', COALESCE((SELECT jsonb_agg(jsonb_build_object('message_id', r.message_id) ORDER BY r.position, r.message_id) FROM public.build_source_messages r  WHERE r.build_id = b.id), '[]'::jsonb),
    'schematics', COALESCE((SELECT jsonb_agg(jsonb_build_object('id', r.id, 'file_sha256', r.file_sha256, 'is_primary', r.is_primary, 'original_filename', r.original_filename, 'uploaded_by_account_id', r.uploaded_by_account_id, 'visibility', r.visibility, 'license_code', r.license_code, 'rights_attested_at', r.rights_attested_at, 'rights_attested_by_account_id', r.rights_attested_by_account_id, 'published_at', r.published_at, 'withdrawn_at', r.withdrawn_at) ORDER BY r.id) FROM public.build_schematics r  WHERE r.build_id = b.id), '[]'::jsonb)
) || jsonb_strip_nulls(jsonb_build_object(
    'entrances', (SELECT jsonb_build_object('door_width', e.door_width, 'door_height', e.door_height, 'door_depth', e.door_depth, 'normal_opening_time', e.opening_time, 'normal_closing_time', e.closing_time, 'visible_opening_time', e.opening_visible_time, 'visible_closing_time', e.closing_visible_time, 'opening_reset_time', e.opening_reset_time, 'closing_reset_time', e.closing_reset_time, 'normal_opening_time_approximate', e.opening_time_approximate, 'normal_closing_time_approximate', e.closing_time_approximate, 'visible_opening_time_approximate', e.opening_visible_time_approximate, 'visible_closing_time_approximate', e.closing_visible_time_approximate, 'opening_reset_time_approximate', e.opening_reset_time_approximate, 'closing_reset_time_approximate', e.closing_reset_time_approximate) FROM public.entrances e WHERE e.build_id = b.id AND b.category = 'Entrance')
))
FROM public.builds b
-- An expandable or tileable door keeps the measurements of the pictured door here, not in its columns.
LEFT JOIN LATERAL (SELECT scaling -> 'example' AS example FROM public.doors WHERE build_id = b.id) s ON true
WHERE b.id = target_build_id;
$$;
""",
    """
CREATE OR REPLACE FUNCTION public.enforce_build_category_subtype() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    target_ids bigint[];
    target_id bigint;
    build_category text;
    expected_table text;
    door_count integer;
    extender_count integer;
    utility_count integer;
    entrance_count integer;
    other_count integer;
BEGIN
    -- Each build has exactly one row in the subtype table named by its category, which is what
    -- SQLAlchemy's joined-table inheritance needs to load it. Deferred, because the ORM inserts
    -- the builds row before the subtype row.
    IF TG_TABLE_NAME = 'builds' THEN
        target_ids := ARRAY[CASE WHEN TG_OP = 'DELETE' THEN OLD.id ELSE NEW.id END];
        IF TG_OP = 'UPDATE' AND OLD.id IS DISTINCT FROM NEW.id THEN
            target_ids := array_append(target_ids, OLD.id);
        END IF;
    ELSE
        target_ids := ARRAY[CASE WHEN TG_OP = 'DELETE' THEN OLD.build_id ELSE NEW.build_id END];
        IF TG_OP = 'UPDATE' AND OLD.build_id IS DISTINCT FROM NEW.build_id THEN
            target_ids := array_append(target_ids, OLD.build_id);
        END IF;
    END IF;

    FOREACH target_id IN ARRAY target_ids LOOP
        -- See enforce_vote_session_kind_subtype for why NO KEY UPDATE.
        SELECT category INTO build_category FROM public.builds WHERE id = target_id FOR NO KEY UPDATE;
        IF NOT FOUND THEN
            CONTINUE;
        END IF;

        SELECT
            (SELECT count(*) FROM public.doors WHERE build_id = target_id),
            (SELECT count(*) FROM public.extenders WHERE build_id = target_id),
            (SELECT count(*) FROM public.utilities WHERE build_id = target_id),
            (SELECT count(*) FROM public.entrances WHERE build_id = target_id),
            (SELECT count(*) FROM public.other_builds WHERE build_id = target_id)
        INTO door_count, extender_count, utility_count, entrance_count, other_count;

        expected_table := CASE build_category
            WHEN 'door' THEN 'doors'
            WHEN 'extender' THEN 'extenders'
            WHEN 'utility' THEN 'utilities'
            WHEN 'entrance' THEN 'entrances'
            WHEN 'other' THEN 'other_builds'
        END;

        IF NOT (
            door_count + extender_count + utility_count + entrance_count + other_count = CASE WHEN build_category = 'door' THEN 2 ELSE 1 END
            AND CASE expected_table
                WHEN 'doors' THEN door_count
                WHEN 'extenders' THEN extender_count
                WHEN 'utilities' THEN utility_count
                WHEN 'entrances' THEN entrance_count
                WHEN 'other_builds' THEN other_count
            END = 1
        ) THEN
            RAISE EXCEPTION USING
                ERRCODE = 'check_violation',
                MESSAGE = format(
                    'build %s category %s has subtype counts doors=%s, extenders=%s, utilities=%s, '
                    'entrances=%s, other_builds=%s',
                    target_id, build_category, door_count, extender_count, utility_count, entrance_count,
                    other_count
                ),
                SCHEMA = 'public',
                TABLE = 'builds',
                CONSTRAINT = 'builds_category_subtype_check';
        END IF;
    END LOOP;

    RETURN NULL;
END;
$$;
""",
    """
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

    -- A link change queues only the Discord sync.
    IF TG_TABLE_NAME <> 'build_links' THEN
        PERFORM public.upsert_search_projection_request(
            'build', target_build_id::text, CASE WHEN build_deleted THEN 'delete' ELSE 'upsert' END
        );

        IF target_kind IN ('door', 'extender', 'entrance', 'utility') OR previous_kind IN ('door', 'extender', 'entrance', 'utility') THEN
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
                WHERE kind IN ('door', 'extender', 'entrance', 'utility')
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
)
