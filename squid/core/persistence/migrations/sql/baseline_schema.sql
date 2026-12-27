-- The application schema at revision f3b8d61c7e29, from pg_dump. Four expressions are written as
-- first declared, because PostgreSQL stores pg_dump's expanded form differently.

CREATE EXTENSION IF NOT EXISTS btree_gist WITH SCHEMA public;

CREATE EXTENSION IF NOT EXISTS fuzzystrmatch WITH SCHEMA public;

CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public;

CREATE EXTENSION IF NOT EXISTS unaccent WITH SCHEMA public;

CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public;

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
        WHERE EXISTS (
            SELECT 1 FROM jsonb_array_elements(b.release_declaration -> 'editions') e
            WHERE e ->> 'edition' = target_edition AND coalesce(e -> 'claims', '[]') = '[]'
        )
          -- Other text is a release the catalogue lacks, so the submission date says nothing.
          AND coalesce(lower(btrim(b.version_spec)), '') IN ('', lower(target_edition))
          AND NOT EXISTS (
              SELECT 1 FROM public.build_version_reports r JOIN public.versions v ON v.id = r.version_id
              WHERE r.build_id = b.id AND r.status = 'confirmed' AND v.edition = target_edition
          )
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

CREATE FUNCTION public.begin_build_edit(edit_context jsonb) RETURNS void
    LANGUAGE plpgsql
    AS $$
BEGIN
    IF nullif(current_setting('squid.build_edit_context', true), '') IS NOT NULL THEN
        RAISE EXCEPTION 'Only one build editing scope is allowed per transaction' USING ERRCODE = '55000';
    END IF;
    IF jsonb_typeof(edit_context) IS DISTINCT FROM 'object'
        OR nullif(btrim(edit_context->>'source'), '') IS NULL
        OR num_nonnulls(edit_context->>'actor_account_id', edit_context->>'actor_system') <> 1
        OR (edit_context->>'actor_account_id')::integer <= 0
        OR (edit_context->>'actor_system' IS NOT NULL AND btrim(edit_context->>'actor_system') = '')
        OR (edit_context->>'correlation_kind' IS NULL) <> (edit_context->>'correlation_id' IS NULL)
        OR (edit_context->>'operation') IS NULL
        OR (edit_context->>'operation') NOT IN ('create', 'edit', 'moderation', 'recalculation', 'schematic', 'account_merge', 'delete')
        OR (edit_context->>'operation_id') IS NULL
    THEN
        RAISE EXCEPTION 'Invalid build edit context' USING ERRCODE = '22023';
    END IF;
    PERFORM (edit_context->>'operation_id')::uuid;
    PERFORM set_config('squid.build_edit_context',
        (edit_context || jsonb_build_object('transaction_id', txid_current()))::text, true);
    PERFORM set_config('squid.build_edit_open', 'true', true);
END;
$$;

CREATE FUNCTION public.build_credit_accounts(target_build_id bigint DEFAULT NULL::bigint) RETURNS TABLE(build_id bigint, "position" smallint, account_id integer, name text, role text)
    LANGUAGE sql STABLE
    AS $$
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

CREATE FUNCTION public.build_history_credit_names_account(credit jsonb, target_account integer) RETURNS boolean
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

CREATE FUNCTION public.build_history_snapshot_v1(target_build_id bigint) RETURNS jsonb
    LANGUAGE sql STABLE
    SET "TimeZone" TO 'UTC'
    AS $$
SELECT jsonb_build_object(
    'build', jsonb_build_object('submission_status', b.submission_status, 'extra_info', b.extra_info, 'retained_media_ids', b.retained_media_ids, 'width', b.width, 'height', b.height, 'depth', b.depth, 'reported_volume', b.reported_volume, 'reported_volume_approximate', b.reported_volume_approximate, 'dimensions_approximate', b.dimensions_approximate, 'completion_time', b.completion_time, 'submission_time', b.submission_time, 'category', b.category, 'ai_generated', b.ai_generated, 'record_eligible', b.record_eligible, 'release_declaration', b.release_declaration, 'version_spec', b.version_spec, 'timing_convention', b.timing_convention, 'completion_at', b.completion_at, 'completion_evidence', b.completion_evidence, 'description', b.description, 'submitter_account_id', b.submitter_account_id, 'display_name', b.display_name, 'server_address', b.server_address, 'server_coordinates', b.server_coordinates, 'server_command', b.server_command, 'source_submission_draft_id', b.source_submission_draft_id, 'sponsor_installation_id', b.sponsor_installation_id, 'sponsor_display_name', b.sponsor_display_name, 'sponsor_address', b.sponsor_address, 'sponsor_description', b.sponsor_description, 'sponsor_website_url', b.sponsor_website_url, 'predecessor_id', b.predecessor_id, 'iteration_note', b.iteration_note),
    'doors', (SELECT jsonb_build_object('orientation', d.orientation, 'door_width', d.door_width, 'door_height', d.door_height, 'door_depth', d.door_depth, 'expansion', d.parameterization, 'normal_opening_time', d.opening_time, 'normal_closing_time', d.closing_time, 'visible_opening_time', d.opening_visible_time, 'visible_closing_time', d.closing_visible_time, 'opening_reset_time', d.opening_reset_time, 'closing_reset_time', d.closing_reset_time, 'normal_opening_time_approximate', d.opening_time_approximate, 'normal_closing_time_approximate', d.closing_time_approximate, 'visible_opening_time_approximate', d.opening_visible_time_approximate, 'visible_closing_time_approximate', d.closing_visible_time_approximate, 'opening_reset_time_approximate', d.opening_reset_time_approximate, 'closing_reset_time_approximate', d.closing_reset_time_approximate) FROM (SELECT e.*, door.orientation, door.parameterization FROM public.entrances e JOIN public.doors door USING (build_id)) d WHERE d.build_id = b.id),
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
)) FROM public.builds b WHERE b.id = target_build_id;
$$;

CREATE FUNCTION public.bump_collection_membership_revision() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    UPDATE collections SET revision = revision + 1, updated_at = now()
    WHERE id = OLD.collection_id;
    RETURN NULL;
END;
$$;

CREATE FUNCTION public.bump_permission_epoch() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    new_version bigint;
BEGIN
    -- Statement-level, so a bulk grant bumps once rather than per row.
    UPDATE public.permission_epoch
    SET version = version + 1, updated_at = now()
    WHERE id = 1
    RETURNING version INTO new_version;

    -- Same contract as squid_domain_events: NOTIFY arrives only after commit and
    -- is a latency hint. Watchers poll permission_epoch as the durable signal, so
    -- a dropped notification costs latency rather than correctness.
    --
    -- The singleton row is created by the migration that installs this trigger,
    -- so a missing one means someone deleted it. Skip the notify rather than
    -- error: a permission write failing outright would be far worse than a stale
    -- cache, and the watchers' wall-clock backstop still bounds the staleness.
    IF new_version IS NOT NULL THEN
        PERFORM pg_notify('squid_permissions', new_version::text);
    END IF;
    RETURN NULL;
END;
$$;

CREATE FUNCTION public.capture_build_edit(target_build_id bigint) RETURNS void
    LANGUAGE plpgsql
    AS $$
DECLARE
    context_value jsonb;
    previous_snapshot jsonb;
    previous_revision bigint;
BEGIN
    context_value := nullif(current_setting('squid.build_edit_context', true), '')::jsonb;
    IF context_value IS NULL OR (context_value->>'transaction_id')::bigint <> txid_current()
        OR current_setting('squid.build_edit_open', true) IS DISTINCT FROM 'true'
    THEN
        RAISE EXCEPTION 'Build changes require an active build editing scope' USING ERRCODE = '55000';
    END IF;
    IF current_setting('squid.build_edit_finalized', true) = txid_current()::text THEN
        RAISE EXCEPTION 'Build history was finalized; no further build changes are allowed' USING ERRCODE = '55000';
    END IF;
    IF EXISTS (SELECT 1 FROM public.build_edit_pending
               WHERE transaction_id = txid_current() AND build_id = target_build_id) THEN
        RETURN;
    END IF;
    -- Serialize every aggregate before taking its first pre-edit snapshot.
    SELECT revision INTO previous_revision FROM public.builds WHERE id = target_build_id FOR UPDATE;
    previous_snapshot := public.build_history_snapshot_v1(target_build_id);
    INSERT INTO public.build_edit_pending(transaction_id, build_id, context, before_snapshot, before_revision)
    VALUES (txid_current(), target_build_id, context_value, previous_snapshot, previous_revision);
END;
$$;

CREATE FUNCTION public.capture_build_edit_trigger() RETURNS trigger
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
            'rights_attested_by_account_id','published_at','withdrawn_at']);
        SELECT jsonb_object_agg(key, value) INTO new_value FROM jsonb_each(new_value)
        WHERE key = ANY(ARRAY['id','build_id','file_sha256','is_primary','original_filename',
            'uploaded_by_account_id','visibility','license_code','rights_attested_at',
            'rights_attested_by_account_id','published_at','withdrawn_at']);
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

CREATE FUNCTION public.check_permission_role_include_cycle() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    -- Serialize graph checks; the next query gets a fresh READ COMMITTED snapshot.
    -- Repeatable-read snapshots cannot see an edge committed while waiting.
    IF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION 'role inclusion writes require READ COMMITTED isolation'
            USING ERRCODE = '0A000';
    END IF;
    -- A guild role must not change what a global role grants, and one guild's role must not
    -- change another guild's. Global roles may be included anywhere.
    IF EXISTS (
        SELECT 1
        FROM permission_roles role, permission_roles included
        WHERE role.id = NEW.role_id AND included.id = NEW.included_role_id
          AND included.guild_id IS NOT NULL AND included.guild_id IS DISTINCT FROM role.guild_id
    ) THEN
        RAISE EXCEPTION 'permission role may only include global roles or roles of its own guild'
            USING ERRCODE = '23514', CONSTRAINT = 'permission_role_includes_scope';
    END IF;
    PERFORM pg_advisory_xact_lock(1936812391, 1);
    IF EXISTS (
        WITH RECURSIVE reachable(id) AS (
            SELECT NEW.included_role_id
            UNION
            SELECT edge.included_role_id
            FROM permission_role_includes edge JOIN reachable ON edge.role_id = reachable.id
        )
        SELECT 1 FROM reachable WHERE id = NEW.role_id
    ) THEN
        RAISE EXCEPTION 'permission role inclusion cycle'
            USING ERRCODE = '23514', CONSTRAINT = 'permission_role_includes_acyclic';
    END IF;
    RETURN NEW;
END;
$$;

CREATE FUNCTION public.close_build_edit() RETURNS void
    LANGUAGE plpgsql
    AS $$
BEGIN
    PERFORM set_config('squid.build_edit_open', 'false', true);
END;
$$;

CREATE FUNCTION public.delete_vote_session_after_build_vote_session_delete() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    -- A build session has exactly one subtype row (vote_sessions_kind_subtype_check), so losing
    -- it, usually through the cascade from a deleted build, leaves a session nothing can show.
    -- When the delete cascaded from vote_sessions itself, the parent is already gone.
    DELETE FROM public.vote_sessions WHERE id = OLD.vote_session_id AND kind = 'build';
    RETURN NULL;
END;
$$;

CREATE FUNCTION public.emit_domain_event() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
        DECLARE
            target_type text;
            target_kind text;
            target_id bigint;
            target_payload jsonb;
            target_schema_version integer := 1;
        BEGIN
            -- Unlike discord_sync_queue, this log records transitions, so an UPDATE that
            -- rewrites a column to the value it already held must not produce an event.
            IF TG_TABLE_NAME = 'builds' THEN
                IF TG_OP = 'INSERT' THEN
                    target_kind := 'build';
                    target_id := NEW.id;
                    target_type := 'build.submitted';
                    target_schema_version := 2;
                    target_payload := jsonb_build_object(
                        'status', NEW.submission_status,
                        'submitter_account_id', NEW.submitter_account_id,
                        'category', NEW.category
                    );
                    PERFORM public.publish_domain_event(
                        target_type, target_schema_version, target_kind, target_id, target_payload
                    );
                    RETURN NULL;
                END IF;
                IF OLD.submission_status IS NOT DISTINCT FROM NEW.submission_status THEN RETURN NULL; END IF;
                target_kind := 'build';
                target_id := NEW.id;
                target_schema_version := 3;
                IF NEW.submission_status = 1 THEN
                    target_type := 'build.confirmed';
                ELSIF NEW.submission_status = 2 THEN
                    target_type := 'build.denied';
                ELSE
                    RETURN NULL;
                END IF;
                target_payload := jsonb_build_object(
                    'previous_status', OLD.submission_status,
                    'status', NEW.submission_status,
                    'submitter_account_id', NEW.submitter_account_id,
                    'category', NEW.category,
                    'first_confirmation', NEW.submission_status = 1 AND NOT EXISTS (
                        SELECT 1
                        FROM public.domain_events
                        WHERE aggregate_kind = 'build'
                          AND aggregate_id = NEW.id
                          AND event_type = 'build.confirmed'
                    )
                );
            ELSE
                IF OLD.status IS NOT DISTINCT FROM NEW.status OR NEW.status <> 'closed' THEN RETURN NULL; END IF;
                target_kind := 'vote_session';
                target_id := NEW.id;
                target_type := 'vote_session.closed';
                target_payload := jsonb_build_object('kind', NEW.kind, 'result', NEW.result);
            END IF;

            PERFORM public.publish_domain_event(
                target_type, target_schema_version, target_kind, target_id, target_payload
            );

            RETURN NULL;
        END;
        $$;

CREATE FUNCTION public.enforce_build_category_subtype() RETURNS trigger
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
            WHEN 'Door' THEN 'doors'
            WHEN 'Extender' THEN 'extenders'
            WHEN 'Utility' THEN 'utilities'
            WHEN 'Entrance' THEN 'entrances'
            WHEN 'Other' THEN 'other_builds'
        END;

        IF NOT (
            door_count + extender_count + utility_count + entrance_count + other_count = CASE WHEN build_category = 'Door' THEN 2 ELSE 1 END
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

CREATE FUNCTION public.enforce_vote_session_kind_subtype() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    target_ids bigint[];
    target_id bigint;
    session_kind text;
    build_count integer;
    delete_log_count integer;
    generic_count integer;
BEGIN
    IF TG_TABLE_NAME = 'vote_sessions' THEN
        target_ids := ARRAY[CASE WHEN TG_OP = 'DELETE' THEN OLD.id ELSE NEW.id END];
        IF TG_OP = 'UPDATE' AND OLD.id IS DISTINCT FROM NEW.id THEN
            target_ids := array_append(target_ids, OLD.id);
        END IF;
    ELSE
        target_ids := ARRAY[
            CASE WHEN TG_OP = 'DELETE' THEN OLD.vote_session_id ELSE NEW.vote_session_id END
        ];
        IF TG_OP = 'UPDATE' AND OLD.vote_session_id IS DISTINCT FROM NEW.vote_session_id THEN
            target_ids := array_append(target_ids, OLD.vote_session_id);
        END IF;
    END IF;

    FOREACH target_id IN ARRAY target_ids LOOP
        -- The foreign keys take KEY SHARE locks while inserting subtype rows. NO KEY
        -- UPDATE stays compatible with those locks while serializing the final checks
        -- of two transactions that target the same vote session.
        SELECT kind
        INTO session_kind
        FROM public.vote_sessions
        WHERE id = target_id
        FOR NO KEY UPDATE;

        IF NOT FOUND THEN
            CONTINUE;
        END IF;

        SELECT
            (SELECT count(*) FROM public.build_vote_sessions WHERE vote_session_id = target_id),
            (SELECT count(*) FROM public.delete_log_vote_sessions WHERE vote_session_id = target_id),
            (SELECT count(*) FROM public.generic_vote_sessions WHERE vote_session_id = target_id)
        INTO build_count, delete_log_count, generic_count;

        IF NOT (
            (session_kind IN ('build', 'build_edit') AND build_count = 1 AND delete_log_count = 0 AND generic_count = 0
                AND (session_kind = 'build_edit') = EXISTS (
                    SELECT 1 FROM public.build_vote_sessions
                    WHERE vote_session_id = target_id AND proposal_revision IS NOT NULL
                ))
            OR (session_kind = 'delete_log' AND build_count = 0 AND delete_log_count = 1 AND generic_count = 0)
            OR (session_kind = 'generic' AND build_count = 0 AND delete_log_count = 0 AND generic_count = 1)
        ) THEN
            RAISE EXCEPTION USING
                ERRCODE = 'check_violation',
                MESSAGE = format(
                    'vote session %s kind %s has subtype counts build=%s, delete_log=%s, generic=%s',
                    target_id,
                    session_kind,
                    build_count,
                    delete_log_count,
                    generic_count
                ),
                SCHEMA = 'public',
                TABLE = 'vote_sessions',
                CONSTRAINT = 'vote_sessions_kind_subtype_check';
        END IF;
    END LOOP;

    RETURN NULL;
END;
$$;

CREATE FUNCTION public.enqueue_alias_search() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    editions text[];
    versions smallint[];
BEGIN
    IF TG_OP = 'INSERT' THEN
        SELECT array_agg(edition), array_agg(version_id) INTO editions, versions FROM new_rows;
    ELSIF TG_OP = 'DELETE' THEN
        SELECT array_agg(edition), array_agg(version_id) INTO editions, versions FROM old_rows;
    ELSE
        SELECT array_agg(moved.edition), array_agg(moved.version_id) INTO editions, versions
        FROM new_rows n
        JOIN old_rows o ON (o.edition, o.name) = (n.edition, n.name)
        CROSS JOIN LATERAL (VALUES (n.edition, n.version_id), (o.edition, o.version_id)) AS moved(edition, version_id)
        WHERE n.version_id IS DISTINCT FROM o.version_id;
    END IF;
    IF editions IS NULL THEN
        RETURN NULL;
    END IF;
    PERFORM public.upsert_search_projection_requests(
        'record',
        ARRAY(
            SELECT 'record:' || t.id::text || '@' || target.version_id::text
            FROM unnest(editions, versions) AS target(edition, version_id)
            JOIN public.record_timeline_titles t ON t.edition = target.edition
            WHERE target.version_id IS NOT NULL
        ),
        'upsert'
    );
    RETURN NULL;
END;
$$;

CREATE FUNCTION public.enqueue_build_change() RETURNS trigger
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
        target_kind := lower(CASE WHEN TG_OP = 'DELETE' THEN OLD.category ELSE NEW.category END);
        IF TG_OP = 'UPDATE' THEN
            previous_kind := lower(OLD.category);
        END IF;
    ELSE
        -- When the row is going away with its build, the build's own trigger queues the deletion.
        target_build_id := CASE WHEN TG_OP = 'DELETE' THEN OLD.build_id ELSE NEW.build_id END;
        SELECT lower(category) INTO target_kind FROM public.builds WHERE id = target_build_id;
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

CREATE FUNCTION public.enqueue_build_source_preview_sync() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    PERFORM public.upsert_discord_sync_request('build', source.build_id::text, 'refresh')
    FROM public.build_source_messages source
    WHERE source.message_id = NEW.id
    ORDER BY source.build_id;

    PERFORM public.upsert_discord_sync_request('vote_session', review.vote_session_id::text, 'refresh')
    FROM public.build_source_messages source
    JOIN public.build_vote_sessions review ON review.build_id = source.build_id
    WHERE source.message_id = NEW.id
    ORDER BY review.vote_session_id;
    RETURN NULL;
END;
$$;

CREATE FUNCTION public.enqueue_dependent_record_search() RETURNS trigger
    LANGUAGE plpgsql
    AS $_$
DECLARE
    kinds text[];
    keys text[];
BEGIN
    IF TG_OP = 'INSERT' THEN
        SELECT array_agg(resource_kind), array_agg(source_key) INTO kinds, keys FROM new_rows;
    ELSIF TG_OP = 'DELETE' THEN
        SELECT array_agg(resource_kind), array_agg(source_key) INTO kinds, keys FROM old_rows;
    ELSE
        SELECT array_agg(n.resource_kind), array_agg(n.source_key) INTO kinds, keys
        FROM new_rows n JOIN old_rows o ON o.id = n.id
        WHERE (n.title, n.status, n.document_data) IS DISTINCT FROM (o.title, o.status, o.document_data);
    END IF;
    IF kinds IS NULL THEN
        RETURN NULL;
    END IF;
    -- CASE keeps the casts away from keys of other kinds.
    PERFORM public.enqueue_title_search(
        ARRAY(
            SELECT DISTINCT c.title_id
            FROM unnest(kinds, keys) AS changed(kind, key)
            JOIN public.record_timeline_outcome_builds b
                ON b.build_id = CASE WHEN changed.kind = 'build' AND changed.key ~ '^[0-9]+$' THEN changed.key::bigint END
                AND NOT b.tied
            JOIN public.record_timeline_current c ON c.outcome_id = b.outcome_id
        )
    );
    PERFORM public.upsert_search_projection_requests(
        'record',
        ARRAY(
            SELECT d.source_key
            FROM unnest(kinds, keys) AS changed(kind, key)
            JOIN public.search_values v
                ON v.field_name = 'category_tag_id'
                AND v.numeric_value = CASE
                    WHEN changed.kind = 'metadata' AND changed.key ~ '^tag:[0-9]+$'
                    THEN split_part(changed.key, ':', 2)::numeric
                END
            JOIN public.search_documents d ON d.id = v.document_id AND d.resource_kind = 'record'
        ),
        'upsert'
    );
    RETURN NULL;
END;
$_$;

CREATE FUNCTION public.enqueue_identity_credited_builds() RETURNS trigger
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

CREATE FUNCTION public.enqueue_metadata_search_projection() RETURNS trigger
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

CREATE FUNCTION public.enqueue_record_tag_change() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    INSERT INTO public.record_recompute_queue (scope_key, build_kind, reasons)
    SELECT build_kind, build_kind, '["tag_change"]'::jsonb
    FROM public.record_input_generations ORDER BY build_kind
    ON CONFLICT (scope_key) DO UPDATE SET
        reasons = EXCLUDED.reasons,
        enqueued_at = now(), available_at = now(), attempts = 0,
        claimed_at = NULL, claim_token = NULL, last_error = NULL;
    RETURN NULL;
END;
$$;

CREATE FUNCTION public.enqueue_registered_door_ranges() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    UPDATE public.record_input_generations SET generation = generation + 1
    WHERE build_kind = NEW.build_kind;
    IF NEW.build_kind = 'door' THEN
        INSERT INTO public.door_range_recompute_queue (query_id)
        SELECT id FROM public.door_range_registrations ORDER BY id
        ON CONFLICT (query_id) DO UPDATE SET
            enqueued_at = now(), available_at = now(),
            claimed_at = NULL, claim_token = NULL;
    END IF;
    RETURN NULL;
END;
$$;

CREATE FUNCTION public.enqueue_starboard_sync() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    IF TG_TABLE_NAME = 'starboards' THEN
        -- A configuration change restyles or re-thresholds every entry on the board.
        PERFORM public.upsert_discord_sync_request(
            'starboard_entry', e.starboard_id || ':' || e.origin_message_id, 'refresh'
        )
        FROM public.starboard_entries e
        WHERE e.starboard_id = CASE WHEN TG_OP = 'DELETE' THEN OLD.id ELSE NEW.id END;
    ELSIF TG_TABLE_NAME = 'messages' THEN
        PERFORM public.upsert_discord_sync_request(
            'starboard_entry', e.starboard_id || ':' || e.origin_message_id, 'refresh'
        )
        FROM public.starboard_entries e
        WHERE e.origin_message_id = CASE WHEN TG_OP = 'DELETE' THEN OLD.id ELSE NEW.id END;
    ELSIF TG_OP = 'DELETE' THEN
        PERFORM public.upsert_discord_sync_request(
            'starboard_entry', OLD.starboard_id || ':' || OLD.origin_message_id, 'delete'
        );
    ELSE
        PERFORM public.upsert_discord_sync_request(
            'starboard_entry', NEW.starboard_id || ':' || NEW.origin_message_id, 'refresh'
        );
    END IF;
    RETURN NULL;
END;
$$;

CREATE FUNCTION public.enqueue_submission_status() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    run_key uuid;
    draft_key uuid;
    target_kind text;
    target_key text;
BEGIN
    IF TG_TABLE_NAME = 'submission_inference_runs' THEN
        IF (CASE WHEN TG_OP = 'DELETE' THEN OLD.inputs ELSE NEW.inputs END)->>'purpose' != 'submission' THEN
            RETURN NULL;
        END IF;
        run_key := CASE WHEN TG_OP = 'DELETE' THEN OLD.id ELSE NEW.id END;
    ELSIF TG_TABLE_NAME = 'submission_drafts' THEN
        draft_key := CASE WHEN TG_OP = 'DELETE' THEN OLD.id ELSE NEW.id END;
        run_key := CASE WHEN TG_OP = 'DELETE' THEN OLD.inference_run_id ELSE NEW.inference_run_id END;
    ELSE
        draft_key := CASE WHEN TG_OP = 'DELETE' THEN OLD.draft_id ELSE NEW.draft_id END;
        SELECT inference_run_id INTO run_key FROM public.submission_drafts WHERE id = draft_key;
    END IF;
    FOR target_kind, target_key IN
        SELECT 'submission_draft', draft_key::text WHERE draft_key IS NOT NULL
        UNION ALL SELECT 'inference_run', run_key::text WHERE run_key IS NOT NULL
    LOOP
        PERFORM public.upsert_discord_sync_request(target_kind, target_key, 'refresh');
    END LOOP;
    RETURN NULL;
END;
$$;

CREATE FUNCTION public.enqueue_timeline_search() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        PERFORM public.enqueue_title_search(ARRAY(SELECT DISTINCT title_id FROM new_rows));
    ELSIF TG_OP = 'DELETE' THEN
        PERFORM public.enqueue_title_search(ARRAY(SELECT DISTINCT title_id FROM old_rows));
    ELSE
        PERFORM public.enqueue_title_search(ARRAY(SELECT title_id FROM new_rows UNION SELECT title_id FROM old_rows));
    END IF;
    RETURN NULL;
END;
$$;

CREATE FUNCTION public.enqueue_title_search(title_ids bigint[]) RETURNS void
    LANGUAGE sql
    AS $$
    SELECT public.upsert_search_projection_requests(
        'record',
        ARRAY(
            SELECT 'record:' || t.id::text
            FROM public.record_timeline_titles t
            WHERE t.id = ANY(title_ids)
            UNION
            SELECT 'record:' || t.id::text || '@' || a.version_id::text
            FROM public.record_timeline_titles t
            JOIN public.record_version_aliases a ON a.edition = t.edition AND a.version_id IS NOT NULL
            WHERE t.id = ANY(title_ids)
        ),
        'upsert'
    );
$$;

CREATE FUNCTION public.enqueue_vote_session_sync() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    target_key bigint;
BEGIN
    IF TG_TABLE_NAME = 'vote_sessions' THEN
        target_key := CASE WHEN TG_OP = 'DELETE' THEN OLD.id ELSE NEW.id END;
        PERFORM public.upsert_discord_sync_request(
            'vote_session', target_key::text, CASE WHEN TG_OP = 'DELETE' THEN 'delete' ELSE 'refresh' END
        );
    ELSE
        -- When the vote is going away with its session, the session's own trigger queues the deletion.
        target_key := CASE WHEN TG_OP = 'DELETE' THEN OLD.vote_session_id ELSE NEW.vote_session_id END;
        IF EXISTS (SELECT 1 FROM public.vote_sessions WHERE id = target_key) THEN
            PERFORM public.upsert_discord_sync_request('vote_session', target_key::text, 'refresh');
        END IF;
    END IF;
    RETURN NULL;
END;
$$;

CREATE FUNCTION public.finish_build_edit_trigger() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    pending public.build_edit_pending%ROWTYPE;
    final_snapshot jsonb;
    final_revision bigint;
    before_id bigint;
    after_id bigint;
    action text;
BEGIN
    SELECT * INTO pending FROM public.build_edit_pending
    WHERE transaction_id = NEW.transaction_id AND build_id = NEW.build_id;
    IF NOT FOUND THEN RETURN NULL; END IF;
    PERFORM set_config('squid.build_edit_finalized', txid_current()::text, true);
    final_snapshot := public.build_history_snapshot_v1(pending.build_id);
    SELECT revision INTO final_revision FROM public.builds WHERE id = pending.build_id;
    IF pending.before_snapshot IS DISTINCT FROM final_snapshot THEN
        -- Child-only and direct SQL writes must invalidate aggregate editors too.
        -- ORM saves already advance the root, so do not advance it a second time.
        IF final_snapshot IS NOT NULL AND final_revision <= pending.before_revision THEN
            UPDATE public.builds SET revision = pending.before_revision + 1
            WHERE id = pending.build_id RETURNING revision INTO final_revision;
        END IF;
        IF pending.before_snapshot IS NOT NULL THEN
            SELECT s.id INTO before_id FROM public.build_edit_history h
            JOIN public.build_history_states s ON s.id = h.after_state_id
            WHERE h.id = (SELECT max(id) FROM public.build_edit_history WHERE build_id = pending.build_id)
                AND s.snapshot = pending.before_snapshot AND s.build_revision = pending.before_revision
                AND s.schema_version = 1;
            IF before_id IS NULL THEN
                INSERT INTO public.build_history_states(build_id, build_revision, schema_version, snapshot)
                VALUES (pending.build_id, pending.before_revision, 1, pending.before_snapshot) RETURNING id INTO before_id;
            END IF;
        END IF;
        IF final_snapshot IS NOT NULL THEN
            INSERT INTO public.build_history_states(build_id, build_revision, schema_version, snapshot)
            VALUES (pending.build_id, final_revision, 1, final_snapshot) RETURNING id INTO after_id;
        END IF;
        action := CASE WHEN before_id IS NULL THEN 'create' WHEN after_id IS NULL THEN 'delete'
                       ELSE pending.context->>'operation' END;
        INSERT INTO public.build_edit_history(build_id, operation_id, operation, source,
            actor_account_id, actor_system, correlation_kind, correlation_id, before_state_id, after_state_id, comment)
        VALUES (pending.build_id, (pending.context->>'operation_id')::uuid, action, pending.context->>'source',
            (pending.context->>'actor_account_id')::integer, pending.context->>'actor_system',
            pending.context->>'correlation_kind', pending.context->>'correlation_id', before_id, after_id, pending.context->>'comment');
    END IF;
    DELETE FROM public.build_edit_pending WHERE transaction_id = pending.transaction_id AND build_id = pending.build_id;
    RETURN NULL;
END;
$$;

CREATE FUNCTION public.get_quantified_version_names() RETURNS TABLE(id smallint, quantified_name text)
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

CREATE FUNCTION public.notify_worker_jobs() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    -- Same contract as squid_domain_events: NOTIFY arrives only after commit and
    -- is a latency hint. Workers still poll their queues as the durable signal.
    -- Only inserts notify: claims are updates, so notifying on them would wake
    -- the worker into another claim, forever.
    PERFORM pg_notify('squid_worker_jobs', TG_TABLE_NAME);
    RETURN NULL;
END;
$$;

CREATE FUNCTION public.publish_domain_event(event_type_input text, schema_version_input integer, aggregate_kind_input text, aggregate_id_input bigint, payload_input jsonb DEFAULT '{}'::jsonb) RETURNS bigint
    LANGUAGE plpgsql
    AS $$
DECLARE
    new_event_id bigint;
BEGIN
    IF event_type_input = '' OR aggregate_kind_input = '' OR schema_version_input < 1 THEN
        RAISE EXCEPTION 'invalid domain event envelope';
    END IF;

    INSERT INTO public.domain_events
        (event_type, schema_version, aggregate_kind, aggregate_id, payload, occurred_at)
    VALUES (
        event_type_input,
        schema_version_input,
        aggregate_kind_input,
        aggregate_id_input,
        coalesce(payload_input, '{}'::jsonb),
        now()
    )
    RETURNING id INTO new_event_id;

    INSERT INTO public.domain_event_deliveries
        (event_id, consumer, available_at, claimed_at, attempts, last_error)
    SELECT new_event_id, consumers.name, now(), NULL, 0, NULL
    FROM public.domain_event_consumers AS consumers;

    -- PostgreSQL delivers NOTIFY only after this transaction commits. It is a
    -- latency hint; durable consumers still poll domain_event_deliveries.
    PERFORM pg_notify('squid_domain_events', new_event_id::text);
    RETURN new_event_id;
END;
$$;

CREATE FUNCTION public.record_submission_decision() RETURNS trigger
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
                'compatibility', b.release_declaration, 'version_spec', b.version_spec, 'dimensions', jsonb_build_array(b.width, b.height, b.depth)))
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
        ELSIF decided_status = 0 AND NEW.before_state_id IS NOT NULL THEN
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

CREATE FUNCTION public.record_work_activity() RETURNS trigger
    LANGUAGE plpgsql
    AS $_$
DECLARE
    attribution jsonb := convert_from(decode(nullif(current_setting('squid.work_attribution', true), ''), 'base64'), 'UTF8')::jsonb;
    item jsonb;
    keys text;
    acquired_claim text;
    transition text := lower(TG_OP);
BEGIN
    -- Only project configured key columns. Job rows can contain large private payloads.
    SELECT string_agg(format('($1).%I AS %I', k, k), ', ')
    INTO keys FROM unnest(TG_ARGV[1:TG_NARGS - 1]) k;

    IF TG_OP = 'DELETE' THEN
        EXECUTE format('SELECT to_jsonb(r) FROM (SELECT %s) r', keys) INTO item USING OLD;
    ELSE
        EXECUTE format('SELECT to_jsonb(r) FROM (SELECT %s) r', keys) INTO item USING NEW;
        IF TG_ARGV[0] = 'preparation' THEN
            IF OLD.preparation_retry_at IS NULL THEN
                transition := 'insert';
            ELSIF NEW.preparation_retry_at IS NULL THEN
                transition := 'delete';
            ELSIF NEW.preparation_attempt IS DISTINCT FROM OLD.preparation_attempt AND NEW.preparation_attempt IS NOT NULL THEN
                acquired_claim := encode(sha256(uuid_send(NEW.preparation_attempt)), 'hex');
                transition := 'claim';
            END IF;
        ELSIF TG_ARGV[0] = 'queue' THEN
            IF NEW.claim_token IS NOT NULL THEN
                IF TG_OP = 'UPDATE' AND NEW.claim_token IS NOT DISTINCT FROM OLD.claim_token THEN
                    -- Lease renewal has the same executor and cause as its acquisition.
                    RETURN NULL;
                END IF;
                acquired_claim := encode(sha256(uuid_send(NEW.claim_token)), 'hex');
                IF TG_OP = 'UPDATE' THEN
                    transition := 'claim';
                END IF;
            END IF;
        END IF;
    END IF;

    INSERT INTO public.work_activity
        (relation, item, transition, acquired_claim, parent_claim, invocation_id,
         operator, effective, credential_id, impersonation_session_id, impersonation_use_id)
    VALUES (TG_TABLE_NAME, item, transition, acquired_claim, attribution->>'parent_claim',
            (attribution->>'invocation_id')::uuid, attribution->>'operator', attribution->>'effective',
            attribution->>'credential_id', (attribution->>'impersonation_session_id')::uuid,
            (attribution->>'impersonation_use_id')::uuid);
    RETURN NULL;
END;
$_$;

CREATE FUNCTION public.redact_build_history_credits(snapshot jsonb, target_account integer, known_credits jsonb) RETURNS jsonb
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

CREATE FUNCTION public.redact_deleted_account_build_history() RETURNS trigger
    LANGUAGE plpgsql
    SET "squid.redacting_build_history" TO 'true'
    AS $$
DECLARE
    known_credits jsonb;
BEGIN
    -- Earlier states may record the same credit and name before it was linked.
    SELECT COALESCE(jsonb_agg(DISTINCT jsonb_build_array(credit->'credit_id', credit->'name')), '[]'::jsonb)
    INTO known_credits
    FROM (
        SELECT snapshot FROM public.build_history_states
        UNION ALL
        SELECT before_snapshot FROM public.build_edit_pending WHERE transaction_id = txid_current()
    ) AS states
    CROSS JOIN LATERAL jsonb_array_elements(states.snapshot->'credits') AS item(credit)
    WHERE credit->>'credit_id' IS NOT NULL AND public.build_history_credit_names_account(credit, NEW.id);

    WITH redactions AS MATERIALIZED (
        SELECT id, snapshot, public.redact_build_history_credits(snapshot, NEW.id, known_credits) AS redacted
        FROM public.build_history_states
    )
    UPDATE public.build_history_states AS state SET snapshot = redactions.redacted
    FROM redactions
    WHERE state.id = redactions.id AND state.snapshot = redactions.snapshot
        AND redactions.snapshot IS DISTINCT FROM redactions.redacted;

    -- The editing scope can still append its before-state at commit.
    UPDATE public.build_edit_pending
    SET before_snapshot = public.redact_build_history_credits(before_snapshot, NEW.id, known_credits)
    WHERE transaction_id = txid_current() AND before_snapshot IS NOT NULL;

    RETURN NULL;
END;
$$;

CREATE FUNCTION public.refresh_build_compatibility(target_build_id bigint) RETURNS void
    LANGUAGE sql
    AS $$
    WITH bounds AS (
        SELECT b.id AS build_id, e->>'edition' AS edition, lo.release_kind,
               lo.sort_order AS first_order,
               CASE c->>'kind' WHEN 'exact' THEN lo.sort_order WHEN 'between' THEN hi.sort_order END AS last_order,
               coalesce((c->>'exclude')::boolean, false) AS excluded,
               c->>'kind' = 'from' OR coalesce((c->>'onward')::boolean, false) AS onward
        FROM public.builds b
        CROSS JOIN LATERAL jsonb_array_elements(b.release_declaration->'editions') e
        CROSS JOIN LATERAL jsonb_array_elements(e->'claims') c
        JOIN public.versions lo ON lo.edition = e->>'edition' AND lo.label = c->>'first'
        LEFT JOIN public.versions hi ON hi.edition = lo.edition AND hi.label = c->>'last'
        WHERE (target_build_id IS NULL OR b.id = target_build_id)
          AND (c->>'kind' <> 'between' OR hi.release_kind = lo.release_kind)
    ), selections AS (
        SELECT r.build_id, v.id AS version_id, bool_or(r.excluded) AS excluded,
               bool_or(r.onward AND NOT r.excluded) AS onward
        FROM bounds r JOIN public.versions v ON v.edition = r.edition AND v.release_kind = r.release_kind
            AND v.sort_order >= r.first_order AND (r.last_order IS NULL OR v.sort_order <= r.last_order)
        GROUP BY r.build_id, v.id
    ), declared_releases AS (
        SELECT build_id, version_id, onward FROM selections WHERE NOT excluded
    ), latest_reports AS (
        SELECT DISTINCT ON (build_id, version_id)
            build_id, version_id, id AS report_id, outcome, reported_at
        FROM public.build_version_reports
        WHERE (target_build_id IS NULL OR build_id = target_build_id) AND NOT server_only AND status = 'confirmed'
          AND EXISTS (
              SELECT 1 FROM public.builds b JOIN public.versions v ON v.id = version_id
              WHERE b.id = build_id AND b.release_declaration @>
                  jsonb_build_object('editions', jsonb_build_array(jsonb_build_object('edition', v.edition)))
          )
        ORDER BY build_id, version_id, id DESC
    ), claims AS (
        -- A working result carries on to later releases if the release was the newest one at the time.
        SELECT r.build_id, r.version_id, r.report_id, r.outcome,
               r.outcome <> 'incompatible' AND (coalesce(d.onward, false) OR NOT EXISTS (
                   SELECT 1 FROM public.versions newer
                   WHERE newer.edition = v.edition AND newer.release_kind = v.release_kind
                     AND newer.sort_order > v.sort_order AND newer.released_at <= r.reported_at
               )) AS onward
        FROM latest_reports r
        JOIN public.versions v ON v.id = r.version_id
        LEFT JOIN declared_releases d ON d.build_id = r.build_id AND d.version_id = r.version_id
        UNION ALL
        SELECT declared.build_id, declared.version_id, NULL, 'declared', declared.onward
        FROM declared_releases declared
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
               c.report_id, c.outcome, coalesce(c.onward, false) AS onward,
               coalesce(c.outcome = 'incompatible', false) OR v.breaks_compatibility
                   OR coalesce(x.excluded, false) AS stops
        FROM starts s
        JOIN public.versions v ON v.edition = s.edition AND
            v.release_kind = s.release_kind AND v.sort_order >= s.sort_order
        LEFT JOIN claims c ON c.build_id = s.build_id AND c.version_id = v.id
        LEFT JOIN selections x ON x.build_id = s.build_id AND x.version_id = v.id AND x.excluded
    ), segments AS (
        SELECT *,
            count(*) FILTER (WHERE stops) OVER earlier AS stretch,
            count(*) FILTER (WHERE stops OR outcome IS NOT NULL) OVER earlier AS segment
        FROM releases
        WINDOW earlier AS (PARTITION BY build_id, edition, release_kind ORDER BY sort_order)
    ), inherited AS (
        SELECT build_id, version_id, outcome,
            bool_or(onward) OVER (
                PARTITION BY build_id, edition, release_kind, stretch ORDER BY sort_order
            ) AS onward,
            first_value(version_id) OVER basis AS basis_version_id,
            first_value(report_id) OVER basis AS report_id,
            first_value(outcome) OVER basis AS basis_origin
        FROM segments
        WINDOW basis AS (PARTITION BY build_id, edition, release_kind, segment ORDER BY sort_order)
    ), compatibility AS MATERIALIZED (
        SELECT build_id, version_id, basis_version_id, report_id, basis_origin
        FROM inherited
        WHERE basis_origin <> 'incompatible' AND (outcome IS NOT NULL OR onward)
    ), removed AS (
        DELETE FROM public.build_compatible_versions old
        WHERE (target_build_id IS NULL OR old.build_id = target_build_id)
          AND NOT EXISTS (
              SELECT 1 FROM compatibility c
              WHERE c.build_id = old.build_id AND c.version_id = old.version_id
          )
    )
    INSERT INTO public.build_compatible_versions (build_id, version_id, basis_version_id, report_id, origin)
    SELECT build_id, version_id, basis_version_id, report_id,
           CASE WHEN version_id = basis_version_id THEN basis_origin ELSE 'assumed' END
    FROM compatibility
    ORDER BY build_id, version_id
    ON CONFLICT (build_id, version_id) DO UPDATE SET
        basis_version_id = excluded.basis_version_id, report_id = excluded.report_id, origin = excluded.origin
    WHERE (build_compatible_versions.basis_version_id, build_compatible_versions.report_id, build_compatible_versions.origin)
        IS DISTINCT FROM (excluded.basis_version_id, excluded.report_id, excluded.origin);
    $$;

CREATE FUNCTION public.refresh_compatibility_after_version_claim() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    IF TG_OP = 'DELETE' OR (TG_OP = 'UPDATE' AND OLD.build_id <> NEW.build_id) THEN
        PERFORM public.refresh_build_compatibility(OLD.build_id);
    END IF;
    IF TG_OP <> 'DELETE' THEN
        PERFORM public.refresh_build_compatibility(NEW.build_id);
    END IF;
    RETURN NULL;
END;
    $$;

CREATE FUNCTION public.refresh_tag_translation() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    -- Reuse the tag edit triggers that refresh builds, records, search and Discord.
    UPDATE public.tag_definitions SET updated_at = now()
    WHERE id IN (OLD.tag_id, NEW.tag_id);
    RETURN NULL;
END;
$$;

CREATE FUNCTION public.reject_build_history_mutation() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    IF TG_RELID = 'public.build_history_states'::regclass AND TG_OP = 'UPDATE'
        AND pg_trigger_depth() > 1 AND current_setting('squid.redacting_build_history', true) = 'true'
    THEN
        RETURN NULL;
    END IF;
    RAISE EXCEPTION 'build history is append-only' USING ERRCODE = '55000';
END;
$$;

CREATE FUNCTION public.reject_door_range_snapshot_mutation() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    RAISE EXCEPTION 'Door range snapshots are immutable' USING ERRCODE = '23514';
END;
$$;

CREATE FUNCTION public.reject_submission_finalization_input_update() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    RAISE EXCEPTION USING
        ERRCODE = 'check_violation',
        MESSAGE = 'submission finalization inputs are immutable',
        SCHEMA = 'public',
        TABLE = 'submission_finalization_inputs';
END;
$$;

CREATE FUNCTION public.reject_title_ledger_mutation() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    RAISE EXCEPTION 'the title ledger is append-only' USING ERRCODE = '55000';
END;
$$;

CREATE FUNCTION public.reserve_tag_slug() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    automatic boolean := NEW.slug IS NULL;
    base text;
    candidate text;
BEGIN
    IF automatic THEN
        IF TG_OP = 'UPDATE' AND OLD.slug IS NOT NULL THEN
            RAISE EXCEPTION 'A tag slug cannot be cleared' USING ERRCODE = '23502';
        END IF;
        base := trim(both '-' from regexp_replace(lower(coalesce(NEW.query_name, NEW.display_name)), '[^a-z0-9]+', '-', 'g'));
        candidate := coalesce(nullif(base, ''), 'tag');
        base := candidate;
    ELSE
        candidate := NEW.slug;
    END IF;
    LOOP
        INSERT INTO public.tag_slugs (slug, tag_id) VALUES (candidate, NEW.id)
        ON CONFLICT (slug) DO NOTHING;
        IF FOUND OR EXISTS (SELECT 1 FROM public.tag_slugs WHERE slug = candidate AND tag_id = NEW.id) THEN
            NEW.slug := candidate;
            RETURN NEW;
        END IF;
        IF NOT automatic THEN
            RAISE EXCEPTION 'Tag slug % is already reserved', candidate USING ERRCODE = '23505';
        END IF;
        SELECT base || '-' || string_agg(substr('abcdefghijklmnopqrstuvwxyz0123456789', 1 + floor(random()*36)::int, 1), '')
        INTO candidate FROM generate_series(1, 5);
    END LOOP;
END
$$;

CREATE FUNCTION public.touch_record_listing_revision() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
        BEGIN
            UPDATE record_listing_revisions SET revision = gen_random_uuid() WHERE source = TG_TABLE_NAME;
            RETURN NULL;
        END
        $$;

CREATE TABLE public.work_activity (
    id bigint NOT NULL,
    occurred_at timestamp with time zone DEFAULT clock_timestamp() NOT NULL,
    relation text NOT NULL,
    item jsonb NOT NULL,
    transition text NOT NULL,
    acquired_claim text,
    parent_claim text,
    invocation_id uuid,
    operator text,
    effective text,
    credential_id text,
    impersonation_session_id uuid,
    impersonation_use_id uuid
);

COMMENT ON TABLE public.work_activity IS 'Committed queue transitions and event publications with their executing invocation.';

CREATE FUNCTION public.trace_work_activity(activity_id bigint) RETURNS SETOF public.work_activity
    LANGUAGE sql STABLE
    AS $$
    WITH RECURSIVE ancestry(id) AS (
        SELECT a.id FROM public.work_activity a WHERE a.id = activity_id
        UNION
        SELECT parent.id
        FROM ancestry
        JOIN public.work_activity a ON a.id = ancestry.id
        CROSS JOIN LATERAL (
            -- Each delivery can produce further queues or events in another process.
            SELECT lease.id FROM public.work_activity lease
            WHERE lease.acquired_claim = a.parent_claim AND lease.id < a.id
            UNION ALL
            -- A coalesced queue item may have several producers. Stop at this lifetime's insert.
            (SELECT prev.id FROM public.work_activity prev
             WHERE a.transition <> 'insert' AND prev.relation = a.relation AND prev.item = a.item
               AND prev.id < a.id AND prev.transition <> 'delete'
             ORDER BY prev.id DESC LIMIT 1)
        ) parent
    )
    SELECT a.* FROM ancestry JOIN public.work_activity a USING (id) ORDER BY a.id
    $$;

CREATE FUNCTION public.upsert_discord_sync_request(resource_kind_input text, source_key_input text, action_input text) RETURNS void
    LANGUAGE plpgsql
    AS $$
BEGIN
    -- The generation is drawn from a sequence rather than counted per row. Acknowledging
    -- a job deletes its queue row, so a per-row counter restarted at 1 on the next edit
    -- and could name a revision below one already applied. Sequences are exempt from
    -- rollback, which is exactly what a staleness token needs.
    INSERT INTO public.discord_sync_queue
        (resource_kind, source_key, action, generation, enqueued_at, available_at)
    VALUES (
        resource_kind_input, source_key_input, action_input,
        nextval('public.discord_sync_generation_seq'), now(), now()
    )
    ON CONFLICT (resource_kind, source_key) DO UPDATE
    SET action = EXCLUDED.action,
        generation = EXCLUDED.generation,
        enqueued_at = EXCLUDED.enqueued_at,
        available_at = EXCLUDED.available_at,
        attempts = 0,
        dead_at = NULL,
        last_error = NULL;
END;
$$;

CREATE FUNCTION public.upsert_search_projection_request(resource_kind_input text, source_key_input text, action_input text) RETURNS void
    LANGUAGE plpgsql
    AS $$
BEGIN
    INSERT INTO public.search_projection_queue
        (resource_kind, source_key, action, enqueued_at, available_at)
    VALUES (resource_kind_input, source_key_input, action_input, now(), now())
    ON CONFLICT (resource_kind, source_key) DO UPDATE
    SET action = EXCLUDED.action,
        enqueued_at = EXCLUDED.enqueued_at,
        available_at = EXCLUDED.available_at,
        attempts = 0,
        claimed_at = NULL,
        claim_token = NULL,
        dead_at = NULL,
        last_error = NULL;
END;
$$;

CREATE FUNCTION public.upsert_search_projection_requests(resource_kind_input text, source_keys text[], action_input text) RETURNS void
    LANGUAGE sql
    AS $$
    INSERT INTO public.search_projection_queue (resource_kind, source_key, action, enqueued_at, available_at)
    SELECT resource_kind_input, keys.source_key, action_input, now(), now()
    FROM (SELECT DISTINCT unnest(source_keys) AS source_key) AS keys
    WHERE keys.source_key IS NOT NULL
    ORDER BY keys.source_key
    ON CONFLICT (resource_kind, source_key) DO UPDATE
    SET action = EXCLUDED.action,
        enqueued_at = EXCLUDED.enqueued_at,
        available_at = EXCLUDED.available_at,
        attempts = 0,
        claimed_at = NULL,
        claim_token = NULL,
        dead_at = NULL,
        last_error = NULL;
$$;

CREATE TABLE public.account_identities (
    id bigint NOT NULL,
    account_id integer NOT NULL,
    provider text NOT NULL,
    subject text NOT NULL,
    display_name text,
    verified_at timestamp with time zone DEFAULT now() NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    is_public boolean DEFAULT true NOT NULL,
    avatar_key text,
    username text,
    CONSTRAINT account_identities_provider_check CHECK ((provider = ANY (ARRAY['discord'::text, 'java'::text, 'bedrock'::text]))),
    CONSTRAINT account_identities_subject_check CHECK (((subject = btrim(subject)) AND (subject <> ''::text)))
);

COMMENT ON TABLE public.account_identities IS 'A verified provider subject attached to exactly one account.';

COMMENT ON COLUMN public.account_identities.is_public IS 'Whether this identity appears on the account''s public creator profile.';

COMMENT ON COLUMN public.account_identities.avatar_key IS 'Provider avatar key, such as a Discord avatar hash. Java avatars use the subject UUID.';

COMMENT ON COLUMN public.account_identities.username IS 'Discord username, shown only to staff and the account''s owner.';

ALTER TABLE public.account_identities ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.account_identities_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.account_merge_tickets (
    account_id integer NOT NULL,
    code_digest text NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    offered_to_account_id integer,
    CONSTRAINT account_merge_tickets_code_or_offer CHECK ((((offered_to_account_id IS NULL) = (code_digest <> ''::text)) AND (offered_to_account_id IS DISTINCT FROM account_id))),
    CONSTRAINT account_merge_tickets_expiry_after_creation CHECK ((expires_at > created_at))
);

COMMENT ON TABLE public.account_merge_tickets IS 'A single-use proof that an account consents to being merged into another account.';

COMMENT ON COLUMN public.account_merge_tickets.code_digest IS 'Digest of the code shown once when the ticket is minted; empty for an offer.';

COMMENT ON COLUMN public.account_merge_tickets.expires_at IS 'End of the authentication proof window in which the ticket can be redeemed.';

COMMENT ON COLUMN public.account_merge_tickets.offered_to_account_id IS 'The only account that may redeem this ticket, or None for a code anyone may redeem.';

CREATE TABLE public.account_profiles (
    account_id integer NOT NULL,
    display_name text,
    bio text,
    pronouns text,
    links jsonb DEFAULT '[]'::jsonb NOT NULL,
    hidden boolean DEFAULT false NOT NULL,
    avatar_identity_id bigint,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT account_profiles_bio_length CHECK (((bio IS NULL) OR ((char_length(bio) >= 1) AND (char_length(bio) <= 500)))),
    CONSTRAINT account_profiles_display_name_length CHECK (((display_name IS NULL) OR ((char_length(display_name) >= 1) AND (char_length(display_name) <= 64)))),
    CONSTRAINT account_profiles_display_name_trimmed CHECK (((display_name IS NULL) OR (display_name = btrim(display_name)))),
    CONSTRAINT account_profiles_links_shape CHECK (((jsonb_typeof(links) = 'array'::text) AND (jsonb_array_length(links) <= 10))),
    CONSTRAINT account_profiles_pronouns_length CHECK (((pronouns IS NULL) OR ((char_length(pronouns) >= 1) AND (char_length(pronouns) <= 40))))
);

COMMENT ON TABLE public.account_profiles IS 'Public profile content and visibility choices for an account.';

COMMENT ON COLUMN public.account_profiles.display_name IS 'Public display name, independent of the creator aliases used for build credits.';

COMMENT ON COLUMN public.account_profiles.links IS 'Published links, stored as a JSON array. Replace the tuple when editing links.';

COMMENT ON COLUMN public.account_profiles.hidden IS 'Whether to hide profile content. Aliases and build credits remain public.';

COMMENT ON COLUMN public.account_profiles.avatar_identity_id IS 'Linked identity used for the avatar. Unlinking it clears this choice; writes check account ownership.';

CREATE TABLE public.accounts (
    id integer NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    privacy_notice_version text,
    privacy_notice_acknowledged_at timestamp with time zone,
    public_account_id uuid DEFAULT gen_random_uuid() NOT NULL,
    revision bigint DEFAULT 1 NOT NULL,
    discord_build_indexing_enabled boolean DEFAULT false NOT NULL,
    deleted_at timestamp with time zone,
    title_baseline bigint[],
    CONSTRAINT accounts_privacy_notice_receipt_complete CHECK (((privacy_notice_version IS NULL) = (privacy_notice_acknowledged_at IS NULL))),
    CONSTRAINT accounts_revision_positive CHECK ((revision > 0)),
    CONSTRAINT accounts_tombstone_has_no_receipt CHECK (((deleted_at IS NULL) OR (privacy_notice_version IS NULL)))
);

COMMENT ON TABLE public.accounts IS 'An internal caller independent of every external identity provider.';

COMMENT ON COLUMN public.accounts.id IS 'Internal account identifier; assigned when the account is first saved.';

COMMENT ON COLUMN public.accounts.deleted_at IS 'When the owner deleted the account; the row stays as an empty tombstone for retained references.';

CREATE SEQUENCE public.accounts_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.accounts_id_seq OWNED BY public.accounts.id;

CREATE TABLE public.api_keys (
    id bigint NOT NULL,
    key_id text NOT NULL,
    secret_hash bytea NOT NULL,
    label text NOT NULL,
    scopes text[] DEFAULT '{}'::text[] NOT NULL,
    owner_account_id integer,
    created_by_account_id integer,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    expires_at timestamp with time zone,
    revoked_at timestamp with time zone,
    last_used_at timestamp with time zone,
    last_used_ip inet
);

COMMENT ON TABLE public.api_keys IS 'A revocable high-entropy credential used by an API service client.';

COMMENT ON COLUMN public.api_keys.id IS 'Internal identifier unrelated to the public token key ID.';

COMMENT ON COLUMN public.api_keys.key_id IS 'Public lookup portion of the API token.';

COMMENT ON COLUMN public.api_keys.secret_hash IS 'HMAC-SHA256 digest of the unrecoverable token secret.

Keyed by a deployment pepper that never reaches this database; see
`docs/credential-hashing.md`.';

COMMENT ON COLUMN public.api_keys.label IS 'Human-readable description of the credential''s owner or purpose.';

COMMENT ON COLUMN public.api_keys.scopes IS 'Capabilities granted to this credential.';

COMMENT ON COLUMN public.api_keys.owner_account_id IS 'Optional account responsible for the credential.';

COMMENT ON COLUMN public.api_keys.created_by_account_id IS 'Account that created the credential, when known.';

COMMENT ON COLUMN public.api_keys.created_at IS 'When the credential was created.';

COMMENT ON COLUMN public.api_keys.expires_at IS 'Optional instant after which authentication is rejected.';

COMMENT ON COLUMN public.api_keys.revoked_at IS 'When the credential was revoked, or ``None`` while active.';

COMMENT ON COLUMN public.api_keys.last_used_at IS 'Most recent throttled usage timestamp.';

COMMENT ON COLUMN public.api_keys.last_used_ip IS 'IP address associated with the most recent recorded use.';

ALTER TABLE public.api_keys ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.api_keys_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.build_compatible_versions (
    build_id bigint NOT NULL,
    version_id smallint NOT NULL,
    basis_version_id smallint NOT NULL,
    report_id bigint,
    origin text NOT NULL
);

CREATE TABLE public.build_credits (
    build_id bigint NOT NULL,
    "position" smallint NOT NULL,
    name text NOT NULL,
    kind text NOT NULL,
    username text,
    subject text,
    role text NOT NULL,
    attribution text NOT NULL,
    source_message_id bigint,
    alias_id integer,
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    account_id integer,
    proposed_account_id integer,
    account_source text DEFAULT 'automatic'::text NOT NULL,
    display_role text,
    CONSTRAINT build_credits_account_source_check CHECK ((account_source = ANY (ARRAY['automatic'::text, 'reviewed'::text, 'conflict'::text]))),
    CONSTRAINT build_credits_attribution_valid CHECK ((attribution = ANY (ARRAY['explicit'::text, 'assumed_sender'::text, 'confirmed'::text, 'legacy'::text]))),
    CONSTRAINT build_credits_generic_reference CHECK (((kind <> 'name'::text) OR ((subject IS NULL) AND (username IS NULL)))),
    CONSTRAINT build_credits_kind_valid CHECK ((kind = ANY (ARRAY['name'::text, 'discord'::text, 'minecraft_java'::text, 'minecraft_bedrock'::text, 'unknown'::text, 'common'::text]))),
    CONSTRAINT build_credits_name_valid CHECK (((name = btrim(name)) AND ((char_length(name) >= 1) AND (char_length(name) <= 255)))),
    CONSTRAINT build_credits_no_one_reference CHECK (((kind <> ALL (ARRAY['unknown'::text, 'common'::text])) OR ((subject IS NULL) AND (username IS NULL) AND (alias_id IS NULL) AND (account_id IS NULL) AND (proposed_account_id IS NULL)))),
    CONSTRAINT build_credits_position_nonnegative CHECK (("position" >= 0)),
    CONSTRAINT build_credits_role_valid CHECK ((role = ANY (ARRAY['creator'::text, 'designer'::text, 'layout'::text, 'contributor'::text])))
);

COMMENT ON TABLE public.build_credits IS 'A build contribution and the observed identity used to attribute it.';

CREATE TABLE public.build_edit_history (
    id bigint NOT NULL,
    build_id bigint NOT NULL,
    recorded_at timestamp with time zone DEFAULT clock_timestamp() NOT NULL,
    operation_id uuid NOT NULL,
    operation text NOT NULL,
    source text NOT NULL,
    actor_account_id integer,
    actor_system text,
    correlation_kind text,
    correlation_id text,
    before_state_id bigint,
    after_state_id bigint,
    comment text,
    CONSTRAINT build_history_account_positive CHECK (((actor_account_id IS NULL) OR (actor_account_id > 0))),
    CONSTRAINT build_history_actor_check CHECK ((num_nonnulls(actor_account_id, actor_system) = 1)),
    CONSTRAINT build_history_correlation_check CHECK (((correlation_kind IS NULL) = (correlation_id IS NULL))),
    CONSTRAINT build_history_source_check CHECK (((length(btrim(source)) > 0) AND ((actor_system IS NULL) OR (length(btrim(actor_system)) > 0)))),
    CONSTRAINT build_history_states_check CHECK ((((operation = ANY (ARRAY['baseline'::text, 'create'::text])) AND (before_state_id IS NULL) AND (after_state_id IS NOT NULL)) OR ((operation = 'delete'::text) AND (before_state_id IS NOT NULL) AND (after_state_id IS NULL)) OR ((operation = ANY (ARRAY['edit'::text, 'moderation'::text, 'recalculation'::text, 'schematic'::text, 'account_merge'::text])) AND (before_state_id IS NOT NULL) AND (after_state_id IS NOT NULL))))
);

COMMENT ON TABLE public.build_edit_history IS 'An append-only operation whose states and actor survive live-record deletion.';

ALTER TABLE public.build_edit_history ALTER COLUMN id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME public.build_edit_history_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.build_edit_pending (
    transaction_id bigint NOT NULL,
    build_id bigint NOT NULL,
    context jsonb NOT NULL,
    before_snapshot jsonb,
    before_revision bigint,
    CONSTRAINT build_edit_pending_before_check CHECK (((before_snapshot IS NULL) = (before_revision IS NULL)))
);

COMMENT ON TABLE public.build_edit_pending IS 'Transaction-local work removed by the deferred history trigger before commit.';

CREATE TABLE public.build_favourites (
    account_id integer NOT NULL,
    build_id bigint NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

COMMENT ON TABLE public.build_favourites IS 'A private build bookmark owned by an account.';

CREATE TABLE public.build_history_states (
    id bigint NOT NULL,
    build_id bigint NOT NULL,
    captured_at timestamp with time zone DEFAULT clock_timestamp() NOT NULL,
    build_revision bigint NOT NULL,
    schema_version smallint NOT NULL,
    snapshot jsonb NOT NULL,
    CONSTRAINT build_history_states_revision_positive CHECK ((build_revision > 0)),
    CONSTRAINT build_history_states_schema_positive CHECK ((schema_version > 0)),
    CONSTRAINT build_history_states_snapshot_object CHECK ((jsonb_typeof(snapshot) = 'object'::text))
);

COMMENT ON TABLE public.build_history_states IS 'One observed build state, shared by adjacent history entries.';

ALTER TABLE public.build_history_states ALTER COLUMN id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME public.build_history_states_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.build_image_mirrors (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    build_id bigint NOT NULL,
    url text NOT NULL,
    attempts integer DEFAULT 1 NOT NULL,
    retry_at timestamp with time zone DEFAULT (now() + '00:10:00'::interval) NOT NULL,
    public_url text,
    content bytea,
    content_type text,
    thumbnail_attempts integer DEFAULT 0 NOT NULL,
    thumbnail_retry_at timestamp with time zone,
    thumbnail_url text,
    thumbnail_content bytea,
    medium_url text,
    medium_content bytea,
    preview_version smallint DEFAULT '0'::smallint NOT NULL,
    video_url text,
    video_title text,
    cover_url text
);

COMMENT ON TABLE public.build_image_mirrors IS 'A bounded copy of a linked image, or what a linked video''s host says about it, kept as long as the link.';

COMMENT ON COLUMN public.build_image_mirrors.video_url IS 'The video''s own page, which a short link hides.';

CREATE TABLE public.build_lineage_confirmations (
    build_id bigint NOT NULL,
    revision bigint NOT NULL,
    account_id integer,
    confirmed_at timestamp with time zone DEFAULT now() NOT NULL
);

COMMENT ON TABLE public.build_lineage_confirmations IS 'A credited creator confirmed the source and change note on this build revision.';

CREATE TABLE public.build_links (
    build_id bigint NOT NULL,
    url text NOT NULL,
    media_type text
);

COMMENT ON TABLE public.build_links IS 'A URL associated with a build, such as an image, schematic, or world download.';

CREATE TABLE public.builds (
    id bigint NOT NULL,
    submission_status smallint NOT NULL,
    edited_time timestamp with time zone DEFAULT now() NOT NULL,
    extra_info jsonb DEFAULT '{}'::jsonb NOT NULL,
    width integer,
    height integer,
    depth integer,
    completion_time text,
    submission_time timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    category text NOT NULL,
    ai_generated boolean NOT NULL,
    version_spec text,
    embedding public.vector(1536),
    locked_at timestamp with time zone,
    completion_at timestamp with time zone,
    completion_evidence text,
    description text,
    submitter_account_id integer NOT NULL,
    lock_token uuid,
    lock_expires_at timestamp with time zone,
    revision bigint DEFAULT 1 NOT NULL,
    display_name text,
    source_submission_draft_id uuid,
    sponsor_installation_id uuid,
    sponsor_display_name text,
    sponsor_address text,
    sponsor_description text,
    sponsor_website_url text,
    server_address text,
    server_coordinates text,
    server_command text,
    reported_volume bigint,
    reported_volume_approximate boolean DEFAULT false NOT NULL,
    dimensions_approximate boolean DEFAULT false NOT NULL,
    predecessor_id bigint,
    iteration_note text,
    retained_media_ids uuid[],
    timing_convention text,
    release_declaration jsonb DEFAULT '{"editions": [{"claims": [], "edition": "Java"}]}'::jsonb NOT NULL,
    record_eligible boolean DEFAULT true NOT NULL,
    CONSTRAINT builds_category_check CHECK ((category = ANY (ARRAY['Door'::text, 'Extender'::text, 'Utility'::text, 'Entrance'::text, 'Other'::text]))),
    CONSTRAINT builds_dimensions_precision CHECK (((NOT dimensions_approximate) OR (COALESCE(width, height, depth) IS NOT NULL))),
    CONSTRAINT builds_display_name_valid CHECK (((display_name IS NULL) OR ((display_name = btrim(display_name)) AND (display_name <> ''::text) AND (char_length(display_name) <= 120)))),
    CONSTRAINT builds_iteration_check CHECK ((((predecessor_id IS NULL) AND (iteration_note IS NULL)) OR ((predecessor_id IS NOT NULL) AND (iteration_note IS NOT NULL) AND ((length(btrim(iteration_note)) >= 1) AND (length(btrim(iteration_note)) <= 500))))),
    CONSTRAINT builds_lock_lease_complete CHECK ((((locked_at IS NULL) AND (lock_token IS NULL) AND (lock_expires_at IS NULL)) OR ((locked_at IS NOT NULL) AND (lock_token IS NOT NULL) AND (lock_expires_at IS NOT NULL)))),
    CONSTRAINT builds_reported_volume_positive CHECK ((reported_volume > 0)),
    CONSTRAINT builds_reported_volume_precision CHECK (((NOT reported_volume_approximate) OR (reported_volume IS NOT NULL))),
    CONSTRAINT builds_revision_positive CHECK ((revision > 0)),
    CONSTRAINT builds_sponsor_address_length CHECK (((sponsor_address IS NULL) OR ((char_length(sponsor_address) >= 1) AND (char_length(sponsor_address) <= 255)))),
    CONSTRAINT builds_sponsor_description_length CHECK (((sponsor_description IS NULL) OR ((char_length(sponsor_description) >= 1) AND (char_length(sponsor_description) <= 500)))),
    CONSTRAINT builds_sponsor_display_name_length CHECK (((sponsor_display_name IS NULL) OR ((char_length(sponsor_display_name) >= 1) AND (char_length(sponsor_display_name) <= 80)))),
    CONSTRAINT builds_sponsor_projection_complete CHECK (((sponsor_installation_id IS NOT NULL) OR ((sponsor_display_name IS NULL) AND (sponsor_address IS NULL) AND (sponsor_description IS NULL) AND (sponsor_website_url IS NULL)))),
    CONSTRAINT builds_sponsor_website_valid CHECK (sponsor_website_url IS NULL OR (char_length(sponsor_website_url) BETWEEN 1 AND 2048 AND sponsor_website_url ~ '^https?://')),
    CONSTRAINT builds_timing_convention_check CHECK ((timing_convention = ANY (ARRAY['oldest'::text, 'mid'::text, 'newest'::text]))),
    CONSTRAINT check_status CHECK ((submission_status = ANY (ARRAY[0, 1, 2]))),
    CONSTRAINT submissions_build_depth_check CHECK ((depth > 0)),
    CONSTRAINT submissions_build_height_check CHECK ((height > 0)),
    CONSTRAINT submissions_build_width_check CHECK ((width > 0))
);

COMMENT ON TABLE public.builds IS 'A build submitted by a user.';

COMMENT ON COLUMN public.builds.width IS 'Declared width in blocks; None means unknown.';

COMMENT ON COLUMN public.builds.completion_time IS 'Completion date as supplied by the submitter, including partial dates.';

COMMENT ON COLUMN public.builds.embedding IS 'Application-owned semantic vector stored in the authoritative build row.';

COMMENT ON COLUMN public.builds.revision IS 'Optimistic version checked by explicit repository writes.';

COMMENT ON COLUMN public.builds.source_submission_draft_id IS 'Stable finalization key retained even if the short-lived source draft is later pruned.';

COMMENT ON COLUMN public.builds.sponsor_installation_id IS 'Opaque Paper installation ID snapshotted without a mutable foreign key.';

COMMENT ON COLUMN public.builds.server_address IS 'Minecraft server where players can visit the build.';

COMMENT ON COLUMN public.builds.server_command IS 'Command that takes a player to the build on that server.';

COMMENT ON COLUMN public.builds.release_declaration IS 'Builds are for Java unless something says otherwise.';

CREATE TABLE public.media_artifact_objects (
    object_key text NOT NULL,
    sha256 text NOT NULL,
    byte_size bigint NOT NULL,
    first_upload_id uuid NOT NULL,
    last_upload_id uuid NOT NULL,
    available_at timestamp with time zone DEFAULT now() NOT NULL,
    attempts integer DEFAULT 0 NOT NULL,
    last_error text,
    deleted_at timestamp with time zone,
    cleanup_claimed_at timestamp with time zone,
    cleanup_claim_token uuid,
    first_seen_at timestamp with time zone DEFAULT now() NOT NULL,
    last_seen_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT media_artifact_objects_attempts_nonnegative CHECK ((attempts >= 0)),
    CONSTRAINT media_artifact_objects_cleanup_claim_shape CHECK (((cleanup_claimed_at IS NULL) = (cleanup_claim_token IS NULL))),
    CONSTRAINT media_artifact_objects_sha256_check CHECK ((sha256 ~ '^[0-9a-f]{64}$'::text)),
    CONSTRAINT media_artifact_objects_size_positive CHECK ((byte_size > 0))
);

COMMENT ON TABLE public.media_artifact_objects IS 'Durable lifecycle and cleanup audit state for one content-addressed object.';

CREATE TABLE public.media_artifacts (
    id bigint NOT NULL,
    upload_id uuid NOT NULL,
    role text NOT NULL,
    object_key text NOT NULL,
    content_type text NOT NULL,
    byte_size bigint NOT NULL,
    sha256 text NOT NULL,
    width integer,
    height integer,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT media_artifacts_dimensions_by_role CHECK ((((role = 'report'::text) AND (width IS NULL) AND (height IS NULL)) OR ((role <> 'report'::text) AND (width > 0) AND (height > 0)))),
    CONSTRAINT media_artifacts_role_check CHECK ((role = ANY (ARRAY['output'::text, 'video_thumbnail'::text, 'report'::text]))),
    CONSTRAINT media_artifacts_sha256_check CHECK ((sha256 ~ '^[0-9a-f]{64}$'::text)),
    CONSTRAINT media_artifacts_size_positive CHECK ((byte_size > 0))
);

COMMENT ON TABLE public.media_artifacts IS 'Content-addressed normalized output, video thumbnail, or report metadata.';

CREATE TABLE public.media_uploads (
    id uuid NOT NULL,
    draft_id uuid NOT NULL,
    kind text NOT NULL,
    source_content_type text NOT NULL,
    source_byte_size bigint NOT NULL,
    source_sha256 text NOT NULL,
    source_object_key text NOT NULL,
    raw_deleted_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT media_uploads_content_type_length CHECK (((char_length(source_content_type) >= 1) AND (char_length(source_content_type) <= 255))),
    CONSTRAINT media_uploads_kind_check CHECK ((kind = ANY (ARRAY['image'::text, 'video'::text]))),
    CONSTRAINT media_uploads_source_sha256_check CHECK ((source_sha256 ~ '^[0-9a-f]{64}$'::text)),
    CONSTRAINT media_uploads_source_size_positive CHECK ((source_byte_size > 0))
);

COMMENT ON TABLE public.media_uploads IS 'Immutable raw-upload metadata used to verify worker input.';

CREATE TABLE public.retained_media_previews (
    artifact_id bigint NOT NULL,
    attempts integer NOT NULL,
    retry_at timestamp with time zone NOT NULL,
    square_content bytea,
    medium_content bytea,
    preview_version smallint DEFAULT '0'::smallint NOT NULL
);

COMMENT ON TABLE public.retained_media_previews IS 'Bounded WebP previews and retry state for a retained output.';

CREATE TABLE public.submission_finalization_results (
    job_id uuid NOT NULL,
    build_id bigint NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    submission_id uuid,
    CONSTRAINT submission_finalization_results_build_id_positive CHECK ((build_id > 0))
);

COMMENT ON TABLE public.submission_finalization_results IS 'Immutable build identity retained after successful finalization.';

CREATE TABLE public.submission_receipt_media (
    job_id uuid NOT NULL,
    upload_id uuid NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

COMMENT ON TABLE public.submission_receipt_media IS 'Normalized uploads retained by a committed submission receipt.';

CREATE VIEW public.build_retained_media AS
 SELECT DISTINCT b.id AS build_id,
    b.submission_status,
    a.id AS artifact_id,
    a.upload_id,
    a.content_type,
    a.width,
    a.height,
    (p.medium_content IS NOT NULL) AS preview_ready
   FROM ((((public.builds b
     JOIN LATERAL ( SELECT r.upload_id
           FROM ((public.submission_finalization_results f
             JOIN public.submission_receipt_media r USING (job_id))
             JOIN public.media_uploads u ON ((u.id = r.upload_id)))
          WHERE ((f.build_id = b.id) AND (u.draft_id = b.source_submission_draft_id) AND (b.retained_media_ids IS NULL))
        UNION ALL
         SELECT unnest(b.retained_media_ids) AS upload_id) chosen ON (true))
     JOIN public.media_artifacts a ON ((a.upload_id = chosen.upload_id)))
     JOIN public.media_artifact_objects o ON ((o.object_key = a.object_key)))
     LEFT JOIN public.retained_media_previews p ON ((p.artifact_id = a.id)))
  WHERE ((a.role = 'output'::text) AND (o.deleted_at IS NULL));

CREATE VIEW public.build_retained_previews AS
 SELECT DISTINCT ON (build_id) build_id,
    upload_id,
    content_type,
    width,
    height,
    preview_ready
   FROM public.build_retained_media
  WHERE ((submission_status = 1) AND ((content_type = ANY (ARRAY['image/png'::text, 'image/apng'::text, 'image/jpeg'::text, 'image/gif'::text, 'image/webp'::text])) OR ((content_type ~~ 'video/%'::text) AND preview_ready)))
  ORDER BY build_id, (content_type ~~ 'video/%'::text), artifact_id;

CREATE TABLE public.build_schematics (
    id bigint NOT NULL,
    build_id bigint NOT NULL,
    file_sha256 text NOT NULL,
    is_primary boolean NOT NULL,
    original_filename text,
    width integer NOT NULL,
    height integer NOT NULL,
    length integer NOT NULL,
    allocated_width integer NOT NULL,
    allocated_height integer NOT NULL,
    allocated_length integer NOT NULL,
    block_count integer NOT NULL,
    bounding_volume bigint NOT NULL,
    entity_count integer NOT NULL,
    palette_size integer NOT NULL,
    region_names text[] NOT NULL,
    source_data_version integer,
    declared_name text,
    declared_author text,
    signs jsonb NOT NULL,
    fingerprint_structural text,
    fingerprint_shape text,
    fingerprint_exact text,
    signature_structural text,
    analyzer_version text NOT NULL,
    analysis_schema_version smallint NOT NULL,
    lattice jsonb,
    attached_at timestamp with time zone DEFAULT now() NOT NULL,
    simulation_evidence jsonb,
    visibility text DEFAULT 'legacy_unverified'::text NOT NULL,
    license_code text,
    rights_attested_at timestamp with time zone,
    rights_attested_by_account_id integer,
    published_at timestamp with time zone,
    withdrawn_at timestamp with time zone,
    uploaded_by_account_id integer,
    block_counts jsonb,
    CONSTRAINT build_schematics_block_count_check CHECK ((block_count <= bounding_volume)),
    CONSTRAINT build_schematics_bounding_volume_check CHECK ((bounding_volume = (((width)::bigint * height) * length))),
    CONSTRAINT build_schematics_license_check CHECK (((license_code IS NULL) OR (license_code = ANY (ARRAY['cc_by_4_0'::text, 'cc_by_nc_4_0'::text, 'cc0_1_0'::text, 'all_rights_reserved'::text])))),
    CONSTRAINT build_schematics_measurements_nonnegative CHECK (((width >= 0) AND (height >= 0) AND (length >= 0) AND (allocated_width >= 0) AND (allocated_height >= 0) AND (allocated_length >= 0) AND (block_count >= 0) AND (entity_count >= 0) AND (palette_size >= 0))),
    CONSTRAINT build_schematics_public_is_published CHECK (((visibility <> ALL (ARRAY['public_view'::text, 'public_download'::text])) OR (published_at IS NOT NULL))),
    CONSTRAINT build_schematics_publication_complete CHECK (((visibility <> ALL (ARRAY['public_view'::text, 'public_download'::text])) OR ((rights_attested_at IS NOT NULL) AND (rights_attested_by_account_id IS NOT NULL) AND ((license_code IS NOT NULL) = (visibility = 'public_download'::text))))),
    CONSTRAINT build_schematics_tight_within_allocated CHECK (((width <= allocated_width) AND (height <= allocated_height) AND (length <= allocated_length))),
    CONSTRAINT build_schematics_visibility_check CHECK ((visibility = ANY (ARRAY['legacy_unverified'::text, 'reviewer_only'::text, 'public_view'::text, 'public_download'::text]))),
    CONSTRAINT build_schematics_withdrawn_after_published CHECK (((withdrawn_at IS NULL) OR ((published_at IS NOT NULL) AND (withdrawn_at >= published_at))))
);

COMMENT ON TABLE public.build_schematics IS 'One analyzed file attached to a build, with its publication policy.

Measurements and fingerprints are stored here for duplicate shortlisting. Fingerprint lookups
include analyzer_version because an engine upgrade can change the hashes. Reanalyzing an
attachment updates this evidence without changing its source bytes.';

COMMENT ON COLUMN public.build_schematics.file_sha256 IS 'Digest of the analyzed bytes, which may be shared by several builds.

Deletion is restricted while any attachment references the file.';

COMMENT ON COLUMN public.build_schematics.is_primary IS 'Featured attachment used for generated previews, conversion, and timing measurements.';

COMMENT ON COLUMN public.build_schematics.original_filename IS 'Original display filename; ingestion may also use its extension as a fallback format hint.';

COMMENT ON COLUMN public.build_schematics.width IS 'Tight content width. Machine-read, unlike the human-declared value on `builds`.';

COMMENT ON COLUMN public.build_schematics.allocated_width IS 'Width of the region the file allocates, which can far exceed the tight content.';

COMMENT ON COLUMN public.build_schematics.block_count IS 'Non-air block count, separate from the Door Rules cumulative volume.

The latter includes air pockets and needs hallway, frame, and hitbox review.';

COMMENT ON COLUMN public.build_schematics.bounding_volume IS 'Tight bounding box volume including air. Materialised so it can be range-scanned.';

COMMENT ON COLUMN public.build_schematics.palette_size IS 'How many distinct block states the file declares.';

COMMENT ON COLUMN public.build_schematics.source_data_version IS 'The Minecraft data version the file declares, or `None` when it declares none.';

COMMENT ON COLUMN public.build_schematics.signs IS 'Sign text recovered from the schematic, as `{x, y, z, text}` objects.';

COMMENT ON COLUMN public.build_schematics.fingerprint_structural IS 'Coarse translation-invariant hash used to shortlist files for pairwise comparison.

Matching values can include different block arrangements and do not establish duplication.';

COMMENT ON COLUMN public.build_schematics.fingerprint_shape IS 'Translation- and rotation-invariant identity. This is the primary duplicate index.';

COMMENT ON COLUMN public.build_schematics.fingerprint_exact IS 'Material- and orientation-sensitive identity, the strict tier.';

COMMENT ON COLUMN public.build_schematics.signature_structural IS 'The engine''s structural signature document, kept for pre-filter experiments.';

COMMENT ON COLUMN public.build_schematics.analyzer_version IS 'Engine version that produced these fingerprints; comparisons must use the same version.';

COMMENT ON COLUMN public.build_schematics.analysis_schema_version IS 'Application analysis format version, independent of the engine version.';

COMMENT ON COLUMN public.build_schematics.lattice IS 'The highest-coverage repeating unit cell found, if the build has one.';

COMMENT ON COLUMN public.build_schematics.attached_at IS 'When the file was first attached to this build; reanalysis leaves it unchanged.';

COMMENT ON COLUMN public.build_schematics.simulation_evidence IS 'Staff-triggered tick-engine evidence. It never changes the build''s declared timing.';

COMMENT ON COLUMN public.build_schematics.visibility IS 'Explicit download choice. Existing attachments remain private until re-attested.';

COMMENT ON COLUMN public.build_schematics.uploaded_by_account_id IS 'Account that supplied the file, which can differ from the account attesting publication rights.';

COMMENT ON COLUMN public.build_schematics.block_counts IS 'Non-air blocks per block state, or None for attachments analyzed before counts were stored.';

CREATE SEQUENCE public.build_schematics_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.build_schematics_id_seq OWNED BY public.build_schematics.id;

CREATE TABLE public.build_source_messages (
    build_id bigint NOT NULL,
    message_id bigint NOT NULL,
    "position" smallint NOT NULL
);

COMMENT ON TABLE public.build_source_messages IS 'Association table between builds and the Discord messages they came from.

Many-to-many in both directions: one submission can span a body message plus
follow-up images, and one build-log message can yield several builds at once.
The message side is RESTRICT because a message row is a retained fact that
outlives the builds referring to it; deleting a build only drops the link.';

COMMENT ON COLUMN public.build_source_messages."position" IS 'Submission order, so the first message stays identifiable as the request itself.';

CREATE TABLE public.build_submissions (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    build_id bigint NOT NULL,
    submitter_account_id integer NOT NULL,
    submitted_at timestamp with time zone DEFAULT now() NOT NULL,
    finalization_job_id uuid,
    edit_vote_id bigint,
    base_revision bigint,
    content jsonb NOT NULL,
    decision text DEFAULT 'pending'::text NOT NULL,
    decided_revision bigint,
    CONSTRAINT build_submissions_origin_check CHECK ((((edit_vote_id IS NULL) AND (base_revision IS NULL)) OR ((finalization_job_id IS NULL) AND (edit_vote_id IS NOT NULL) AND (base_revision IS NOT NULL) AND (base_revision > 0))))
);

COMMENT ON TABLE public.build_submissions IS 'A submitted version, retained independently of its draft and voting session.';

CREATE TABLE public.build_tag_assignments (
    build_id bigint NOT NULL,
    tag_id bigint NOT NULL,
    value_type text NOT NULL,
    numeric_value numeric,
    text_value text,
    boolean_value boolean,
    display_unit_key text,
    display_order smallint,
    evidence text,
    origin text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    created_by_account_id integer,
    definition_revision bigint,
    inherited_from bigint,
    CONSTRAINT build_tag_assignments_finite_numeric_check CHECK (((numeric_value IS NULL) OR ((numeric_value)::text <> ALL (ARRAY['NaN'::text, 'Infinity'::text, '-Infinity'::text])))),
    CONSTRAINT build_tag_assignments_order_check CHECK (((display_order IS NULL) OR (display_order >= 0))),
    CONSTRAINT build_tag_assignments_origin_check CHECK ((origin = ANY (ARRAY['submitted'::text, 'inferred'::text, 'moderated'::text, 'legacy_import'::text]))),
    CONSTRAINT build_tag_assignments_typed_value_check CHECK ((((value_type = 'none'::text) AND (num_nonnulls(numeric_value, text_value, boolean_value) = 0)) OR ((value_type = 'numeric'::text) AND (numeric_value IS NOT NULL) AND (num_nonnulls(text_value, boolean_value) = 0)) OR ((value_type = 'text'::text) AND (text_value IS NOT NULL) AND (num_nonnulls(numeric_value, boolean_value) = 0)) OR ((value_type = 'boolean'::text) AND (boolean_value IS NOT NULL) AND (num_nonnulls(numeric_value, text_value) = 0))))
);

COMMENT ON TABLE public.build_tag_assignments IS 'A typed tag value attached to one build.';

COMMENT ON COLUMN public.build_tag_assignments.display_unit_key IS 'Unit used for presentation; the stored numeric value uses the definition''s canonical unit.';

CREATE TABLE public.build_version_reports (
    id bigint NOT NULL,
    build_id bigint NOT NULL,
    version_id smallint NOT NULL,
    outcome text NOT NULL,
    reported_at timestamp with time zone DEFAULT now() NOT NULL,
    account_id bigint,
    server_key text,
    server_only boolean DEFAULT false NOT NULL,
    status text DEFAULT 'confirmed'::text NOT NULL,
    reviewer_id bigint,
    settlement_id uuid,
    settlement text,
    settled_at timestamp with time zone,
    CONSTRAINT build_version_reports_outcome_check CHECK ((outcome = ANY (ARRAY['attested'::text, 'incompatible'::text, 'submission_date'::text]))),
    CONSTRAINT build_version_reports_server_scope CHECK (((NOT server_only) OR (server_key IS NOT NULL))),
    CONSTRAINT build_version_reports_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'confirmed'::text, 'rejected'::text])))
);

COMMENT ON COLUMN public.build_version_reports.status IS 'Only confirmed reports decide which releases the build works in.';

COMMENT ON COLUMN public.build_version_reports.reviewer_id IS 'Who confirmed or rejected a member''s report.';

ALTER TABLE public.build_version_reports ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.build_version_reports_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.build_versions (
    build_id bigint NOT NULL,
    version_id smallint NOT NULL
);

COMMENT ON TABLE public.build_versions IS 'Association table between builds and their versions.';

CREATE TABLE public.build_vote_sessions (
    vote_session_id bigint NOT NULL,
    build_id bigint NOT NULL,
    changes jsonb NOT NULL,
    proposal_revision bigint,
    proposal_patch jsonb,
    public_suggestion boolean DEFAULT false NOT NULL,
    reviewed_revision bigint,
    submission_id uuid,
    comment text,
    CONSTRAINT build_vote_sessions_proposal_check CHECK ((((proposal_revision IS NULL) AND (proposal_patch IS NULL)) OR ((proposal_revision IS NOT NULL) AND (proposal_revision > 0) AND (proposal_patch IS NOT NULL) AND (jsonb_typeof(proposal_patch) = 'object'::text))))
);

COMMENT ON TABLE public.build_vote_sessions IS 'Link a build review to its target and recorded changes.';

CREATE TABLE public.case_staff_role_holders (
    role_id bigint NOT NULL,
    discord_user_id bigint NOT NULL
);

COMMENT ON TABLE public.case_staff_role_holders IS 'A Discord user the bot gave the case staff role, so it knows whom to take it from.';

CREATE TABLE public.catalogue_preferences (
    account_id integer NOT NULL,
    scope text NOT NULL,
    filters text NOT NULL,
    sort text NOT NULL,
    CONSTRAINT catalogue_preferences_scope_check CHECK ((scope = ANY (ARRAY['builds'::text, 'records'::text])))
);

COMMENT ON TABLE public.catalogue_preferences IS 'Saved catalogue filters and sort order for an account and tab.';

CREATE TABLE public.catalogue_reports (
    id bigint NOT NULL,
    build_id bigint,
    note character varying(2000),
    reporter_id bigint,
    reviewer_id bigint,
    kind text NOT NULL,
    category text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    status text DEFAULT 'open'::text NOT NULL,
    resolved_at timestamp with time zone,
    record_id bigint,
    cleanup_revision bigint,
    resolution_id uuid,
    CONSTRAINT catalogue_reports_category_check CHECK (((kind = 'wrong_category'::text) = (category IS NOT NULL))),
    CONSTRAINT catalogue_reports_cleanup_revision_check CHECK (((cleanup_revision IS NULL) OR ((cleanup_revision > 0) AND (kind = 'incorrect_data'::text) AND (reporter_id IS NULL)))),
    CONSTRAINT catalogue_reports_kind_check CHECK ((kind = ANY (ARRAY['incorrect_data'::text, 'invalid'::text, 'wrong_category'::text, 'better_build'::text]))),
    CONSTRAINT catalogue_reports_resolved_check CHECK (((status = 'open'::text) = (resolved_at IS NULL))),
    CONSTRAINT catalogue_reports_status_check CHECK ((status = ANY (ARRAY['open'::text, 'actioned'::text, 'dismissed'::text]))),
    CONSTRAINT catalogue_reports_subject_check CHECK ((((kind = 'better_build'::text) = (record_id IS NOT NULL)) AND ((build_id IS NULL) = (record_id IS NOT NULL))))
);

COMMENT ON TABLE public.catalogue_reports IS 'A visitor''s report that a published build is wrong or that another build should hold a record, retained after review.';

COMMENT ON COLUMN public.catalogue_reports.category IS 'The category the reporter thinks the build belongs in.';

COMMENT ON COLUMN public.catalogue_reports.cleanup_revision IS 'The build revision inspected by the description cleanup, if it filed this report.';

CREATE SEQUENCE public.catalogue_reports_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.catalogue_reports_id_seq OWNED BY public.catalogue_reports.id;

CREATE TABLE public.cli_device_enrollments (
    id uuid NOT NULL,
    device_code_hash bytea NOT NULL,
    user_code_hash bytea NOT NULL,
    public_key bytea NOT NULL,
    client_instance_id uuid NOT NULL,
    label text NOT NULL,
    created_at timestamp with time zone NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    approved_by_account_id integer,
    approved_at timestamp with time zone,
    exchanged_at timestamp with time zone,
    revoked_at timestamp with time zone,
    CONSTRAINT cli_device_enrollments_approval_complete CHECK (((approved_by_account_id IS NULL) = (approved_at IS NULL))),
    CONSTRAINT cli_device_enrollments_device_hash_length CHECK ((octet_length(device_code_hash) = 32)),
    CONSTRAINT cli_device_enrollments_exchange_requires_approval CHECK (((exchanged_at IS NULL) OR (approved_at IS NOT NULL))),
    CONSTRAINT cli_device_enrollments_expiry_after_creation CHECK ((expires_at > created_at)),
    CONSTRAINT cli_device_enrollments_label_length CHECK (((char_length(label) >= 1) AND (char_length(label) <= 80))),
    CONSTRAINT cli_device_enrollments_public_key_length CHECK ((octet_length(public_key) = 32)),
    CONSTRAINT cli_device_enrollments_user_hash_length CHECK ((octet_length(user_code_hash) = 32))
);

COMMENT ON TABLE public.cli_device_enrollments IS 'A browser-approved enrollment storing only digests of bearer codes.';

CREATE TABLE public.cli_devices (
    id uuid NOT NULL,
    account_id integer NOT NULL,
    public_key bytea NOT NULL,
    client_instance_id uuid NOT NULL,
    label text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    last_used_at timestamp with time zone DEFAULT now() NOT NULL,
    revoked_at timestamp with time zone,
    CONSTRAINT cli_devices_label_length CHECK (((char_length(label) >= 1) AND (char_length(label) <= 80))),
    CONSTRAINT cli_devices_last_used_after_creation CHECK ((last_used_at >= created_at)),
    CONSTRAINT cli_devices_public_key_length CHECK ((octet_length(public_key) = 32))
);

COMMENT ON TABLE public.cli_devices IS 'An account-owned Ed25519 CLI device.';

CREATE TABLE public.cli_session_challenges (
    id uuid NOT NULL,
    device_id uuid NOT NULL,
    nonce_hash bytea NOT NULL,
    created_at timestamp with time zone NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    consumed_at timestamp with time zone,
    CONSTRAINT cli_session_challenges_consumed_after_creation CHECK (((consumed_at IS NULL) OR (consumed_at >= created_at))),
    CONSTRAINT cli_session_challenges_expiry_after_creation CHECK ((expires_at > created_at)),
    CONSTRAINT cli_session_challenges_nonce_hash_length CHECK ((octet_length(nonce_hash) = 32))
);

COMMENT ON TABLE public.cli_session_challenges IS 'A one-time device proof nonce stored only as a digest.';

CREATE TABLE public.cli_sessions (
    id uuid NOT NULL,
    device_id uuid NOT NULL,
    token_hash bytea NOT NULL,
    issued_at timestamp with time zone NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    last_seen_at timestamp with time zone NOT NULL,
    revoked_at timestamp with time zone,
    CONSTRAINT cli_sessions_expiry_after_issue CHECK ((expires_at > issued_at)),
    CONSTRAINT cli_sessions_last_seen_after_issue CHECK ((last_seen_at >= issued_at)),
    CONSTRAINT cli_sessions_token_hash_length CHECK ((octet_length(token_hash) = 32))
);

COMMENT ON TABLE public.cli_sessions IS 'A short-lived CLI bearer session storing only its token digest.';

CREATE TABLE public.collection_entries (
    id uuid NOT NULL,
    collection_id uuid NOT NULL,
    "position" integer NOT NULL,
    note text,
    build_id bigint,
    record_id bigint,
    creator_id integer,
    tag_id bigint,
    CONSTRAINT collection_entries_target CHECK ((num_nonnulls(build_id, record_id, creator_id, tag_id) = 1))
);

COMMENT ON TABLE public.collection_entries IS 'One position and note referring to a single catalogue object.';

CREATE TABLE public.collections (
    id uuid NOT NULL,
    owner_account_id integer NOT NULL,
    title text NOT NULL,
    visibility character varying(8) NOT NULL,
    revision integer NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    description text,
    CONSTRAINT collections_description_length CHECK ((length(description) <= 500)),
    CONSTRAINT collections_title_length CHECK (((length(btrim(title)) >= 1) AND (length(btrim(title)) <= 160))),
    CONSTRAINT collections_visibility_check CHECK (visibility IN ('private', 'unlisted', 'public'))
);

COMMENT ON TABLE public.collections IS 'An account''s ordered catalogue collection.';

CREATE TABLE public.conversation_deliveries (
    entry_id bigint NOT NULL,
    thread_id bigint NOT NULL,
    message_id bigint,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

COMMENT ON TABLE public.conversation_deliveries IS 'An entry''s message in its case forum post.

The row is written before the bot sends, so a restart resends with the same nonce rather
than posting twice. `message_id` stays null until Discord accepts the message. A note typed
in the forum is recorded as already delivered.';

CREATE TABLE public.conversation_entries (
    id bigint NOT NULL,
    conversation_id bigint NOT NULL,
    kind text NOT NULL,
    event text,
    author_account_id integer,
    from_staff boolean NOT NULL,
    signed_as_staff boolean DEFAULT false NOT NULL,
    body text,
    reasons jsonb DEFAULT '[]'::jsonb NOT NULL,
    revision bigint,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT conversation_entries_body_check CHECK ((char_length(body) <= 2000)),
    CONSTRAINT conversation_entries_event_check CHECK ((((kind = 'event'::text) = (event IS NOT NULL)) AND ((kind = 'event'::text) OR (body IS NOT NULL)))),
    CONSTRAINT conversation_entries_event_kind_check CHECK ((event = ANY (ARRAY['approved'::text, 'rejected'::text, 'changes_requested'::text, 'resubmitted'::text, 'reopened'::text]))),
    CONSTRAINT conversation_entries_kind_check CHECK ((kind = ANY (ARRAY['message'::text, 'note'::text, 'event'::text]))),
    CONSTRAINT conversation_entries_signature_check CHECK (((NOT signed_as_staff) OR from_staff))
);

COMMENT ON TABLE public.conversation_entries IS 'A message, staff note or review event.

Messages and events never change. A note typed in the case forum follows its Discord message
when that is edited or deleted.';

COMMENT ON COLUMN public.conversation_entries.author_account_id IS 'None when Squid wrote the entry itself.';

COMMENT ON COLUMN public.conversation_entries.signed_as_staff IS 'Shown to participants as "Staff" rather than by name.';

COMMENT ON COLUMN public.conversation_entries.revision IS 'The build revision an event concerns.';

ALTER TABLE public.conversation_entries ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.conversation_entries_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.conversation_threads (
    conversation_id bigint NOT NULL,
    thread_id bigint NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

COMMENT ON TABLE public.conversation_threads IS 'The case forum post that mirrors a conversation on Discord.';

CREATE TABLE public.conversations (
    id bigint NOT NULL,
    awaiting text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    build_id bigint NOT NULL,
    edit_submission_id uuid,
    CONSTRAINT conversations_awaiting_check CHECK ((awaiting = ANY (ARRAY['staff'::text, 'author'::text])))
);

COMMENT ON TABLE public.conversations IS 'A build''s own review, or one proposed edit to it, with who it waits on.';

COMMENT ON COLUMN public.conversations.edit_submission_id IS 'The proposed edit; None for the build''s own review.';

ALTER TABLE public.conversations ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.conversations_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.creator_alias_claims (
    id integer NOT NULL,
    alias_id integer NOT NULL,
    account_id integer NOT NULL,
    status text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    resolved_at timestamp with time zone,
    resolved_by_account_id integer,
    selected_credits jsonb DEFAULT '{}'::jsonb NOT NULL,
    approved_credit_ids jsonb DEFAULT '[]'::jsonb NOT NULL,
    CONSTRAINT creator_alias_claims_resolution_complete CHECK (((status = 'pending'::text) = (resolved_at IS NULL))),
    CONSTRAINT creator_alias_claims_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'approved'::text, 'rejected'::text])))
);

COMMENT ON TABLE public.creator_alias_claims IS 'An account''s request to be credited under a creator alias.';

COMMENT ON COLUMN public.creator_alias_claims.selected_credits IS 'Credit IDs selected at filing and the effective owners staff will review.';

CREATE SEQUENCE public.creator_alias_claims_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.creator_alias_claims_id_seq OWNED BY public.creator_alias_claims.id;

CREATE TABLE public.creator_aliases (
    id integer NOT NULL,
    name text NOT NULL,
    normalized_name text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT creator_aliases_normalized_name_folded CHECK (((normalized_name = btrim(normalized_name)) AND (normalized_name !~ '[A-Z]'::text)))
);

COMMENT ON TABLE public.creator_aliases IS 'A searchable spelling shared by build credits. Ownership is recorded on each credit.';

CREATE SEQUENCE public.creator_aliases_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.creator_aliases_id_seq OWNED BY public.creator_aliases.id;

CREATE TABLE public.delete_log_vote_sessions (
    vote_session_id bigint NOT NULL,
    target_message_id bigint NOT NULL,
    target_channel_id bigint NOT NULL,
    target_server_id bigint NOT NULL
);

COMMENT ON TABLE public.delete_log_vote_sessions IS 'Store the Discord message targeted by a deletion vote.';

CREATE TABLE public.discord_locale_preferences (
    discord_id bigint NOT NULL,
    locale text NOT NULL
);

COMMENT ON TABLE public.discord_locale_preferences IS 'Language for private bot replies to a Discord user.';

CREATE TABLE public.discord_post_sends (
    id integer NOT NULL,
    resource_kind text NOT NULL,
    resource_key text NOT NULL,
    channel_id bigint NOT NULL,
    surface text NOT NULL,
    generation bigint NOT NULL,
    started_at timestamp with time zone DEFAULT now() NOT NULL
);

COMMENT ON TABLE public.discord_post_sends IS 'One Discord send whose returned message has yet to be registered.

The ID doubles as an invisible Discord component ID. Starting well above the
IDs Discord assigns to a layout lets a retry find this bot''s accepted message.';

ALTER TABLE public.discord_post_sends ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.discord_post_sends_id_seq
    START WITH 1048576
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.discord_posts (
    message_id bigint NOT NULL,
    channel_id bigint NOT NULL,
    resource_kind text NOT NULL,
    resource_key text NOT NULL,
    surface text NOT NULL,
    applied_revision bigint DEFAULT 0 NOT NULL,
    posted_at timestamp with time zone DEFAULT now() NOT NULL,
    rendered_at timestamp with time zone,
    suppressed_at timestamp with time zone,
    CONSTRAINT discord_posts_applied_revision_check CHECK ((applied_revision >= 0)),
    CONSTRAINT discord_posts_resource_kind_check CHECK ((resource_kind = ANY (ARRAY['build'::text, 'vote_session'::text, 'starboard_entry'::text, 'inference_run'::text, 'submission_draft'::text]))),
    CONSTRAINT discord_posts_surface_check CHECK ((surface = ANY (ARRAY['build_card'::text, 'build_review'::text, 'vote_card'::text, 'starboard_entry'::text, 'submission_status'::text])))
);

COMMENT ON TABLE public.discord_posts IS 'A bot-owned Discord message displaying a build, vote, or other resource.';

COMMENT ON COLUMN public.discord_posts.channel_id IS 'Copied from the message so the unique index can limit live posts per channel.';

COMMENT ON COLUMN public.discord_posts.resource_kind IS 'The type of resource displayed by this message, used to select its renderer.';

COMMENT ON COLUMN public.discord_posts.resource_key IS 'The resource''s identifier, such as a build ID or a starboard/message ID pair.';

COMMENT ON COLUMN public.discord_posts.surface IS 'The presentation to use, such as a build card or a vote card.';

COMMENT ON COLUMN public.discord_posts.applied_revision IS 'The last rendered queue generation; a larger queued generation means an update is pending.';

COMMENT ON COLUMN public.discord_posts.rendered_at IS 'When a rendered update was last recorded; None until the first update.';

COMMENT ON COLUMN public.discord_posts.suppressed_at IS 'When an external deletion was recorded. Each renderer decides whether to publish a replacement.';

CREATE SEQUENCE public.discord_sync_generation_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

CREATE TABLE public.discord_sync_queue (
    id bigint NOT NULL,
    resource_kind text NOT NULL,
    source_key text NOT NULL,
    action text DEFAULT 'refresh'::text NOT NULL,
    enqueued_at timestamp with time zone DEFAULT now() NOT NULL,
    claimed_at timestamp with time zone,
    attempts integer DEFAULT 0 NOT NULL,
    last_error text,
    dead_at timestamp with time zone,
    generation bigint DEFAULT nextval('public.discord_sync_generation_seq'::regclass) NOT NULL,
    available_at timestamp with time zone DEFAULT now() NOT NULL,
    claim_token uuid,
    CONSTRAINT discord_sync_queue_action_check CHECK ((action = ANY (ARRAY['refresh'::text, 'delete'::text]))),
    CONSTRAINT discord_sync_queue_attempts_nonnegative CHECK ((attempts >= 0)),
    CONSTRAINT discord_sync_queue_claim_complete CHECK (((claimed_at IS NULL) = (claim_token IS NULL))),
    CONSTRAINT discord_sync_queue_resource_kind_check CHECK ((resource_kind = ANY (ARRAY['build'::text, 'vote_session'::text, 'starboard_entry'::text, 'inference_run'::text, 'submission_draft'::text])))
);

COMMENT ON TABLE public.discord_sync_queue IS 'A pending refresh or deletion of a resource''s Discord posts.

Database triggers insert one row per resource and replace its action and
generation when another change arrives. A worker finishing an older generation
releases its claim and leaves the newer request ready for publication.
Workers read the resource''s current state and delete the row on completion.

The generation is compared with each post''s applied revision. Several changes
can share one pending row; this table does not retain their history.';

COMMENT ON COLUMN public.discord_sync_queue.generation IS 'Sequence number used to compare requested work with a post''s applied revision.

The sequence continues after a queue row is deleted, so the next request does
not restart at a revision the post has already rendered.';

COMMENT ON COLUMN public.discord_sync_queue.available_at IS 'Earliest time a worker may claim this row.

Retries move this time forward without changing enqueued_at, preserving queue
order and the age reported by health metrics.';

COMMENT ON COLUMN public.discord_sync_queue.claim_token IS 'Token generated for the current claim.

Completion and failure updates require a matching token and generation.';

ALTER TABLE public.discord_sync_queue ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.discord_sync_queue_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.discord_title_preferences (
    discord_id bigint NOT NULL,
    title_baseline bigint[] NOT NULL
);

COMMENT ON TABLE public.discord_title_preferences IS 'Title preference for a Discord identity without a linked account.';

CREATE TABLE public.domain_event_consumers (
    name text NOT NULL
);

COMMENT ON TABLE public.domain_event_consumers IS 'A registered reader of the event log.';

CREATE TABLE public.domain_event_deliveries (
    event_id bigint NOT NULL,
    consumer text NOT NULL,
    available_at timestamp with time zone DEFAULT now() NOT NULL,
    claimed_at timestamp with time zone,
    attempts integer DEFAULT 0 NOT NULL,
    last_error text,
    dead_at timestamp with time zone,
    claim_token uuid,
    CONSTRAINT domain_event_deliveries_attempts_nonnegative CHECK ((attempts >= 0)),
    CONSTRAINT domain_event_deliveries_claim_complete CHECK (((claimed_at IS NULL) = (claim_token IS NULL)))
);

COMMENT ON TABLE public.domain_event_deliveries IS 'One consumer''s outstanding delivery of one event.';

CREATE TABLE public.domain_events (
    id bigint NOT NULL,
    event_type text NOT NULL,
    aggregate_kind text NOT NULL,
    aggregate_id bigint NOT NULL,
    payload jsonb DEFAULT '{}'::jsonb NOT NULL,
    occurred_at timestamp with time zone DEFAULT now() NOT NULL,
    schema_version smallint DEFAULT 1 NOT NULL,
    CONSTRAINT domain_events_schema_version_positive CHECK ((schema_version > 0))
);

COMMENT ON TABLE public.domain_events IS 'One state transition, recorded once and never coalesced.';

ALTER TABLE public.domain_events ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.domain_events_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.door_range_recompute_queue (
    query_id bigint NOT NULL,
    enqueued_at timestamp with time zone DEFAULT now() NOT NULL,
    available_at timestamp with time zone DEFAULT now() NOT NULL,
    claimed_at timestamp with time zone,
    claim_token uuid,
    attempts integer DEFAULT 0 NOT NULL,
    last_error text,
    CONSTRAINT door_range_recompute_queue_attempts_nonnegative CHECK ((attempts >= 0)),
    CONSTRAINT door_range_recompute_queue_claim_complete CHECK (((claimed_at IS NULL) = (claim_token IS NULL)))
);

COMMENT ON TABLE public.door_range_recompute_queue IS 'One independently retried refresh request per registered door range.';

CREATE TABLE public.door_range_registrations (
    id bigint NOT NULL,
    query_key text NOT NULL,
    query jsonb NOT NULL,
    generation bigint DEFAULT 0 NOT NULL,
    last_checked_at timestamp with time zone,
    CONSTRAINT door_range_registrations_generation_check CHECK ((generation >= 0))
);

COMMENT ON TABLE public.door_range_registrations IS 'A registered range query and its latest reserved computation generation.';

ALTER TABLE public.door_range_registrations ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.door_range_registrations_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.door_range_runs (
    id bigint NOT NULL,
    query_id bigint NOT NULL,
    generation bigint NOT NULL,
    rules_revision_id bigint NOT NULL,
    started_at timestamp with time zone DEFAULT now() NOT NULL,
    completed_at timestamp with time zone,
    result jsonb,
    error text,
    is_active boolean DEFAULT false NOT NULL,
    CONSTRAINT door_range_runs_active_check CHECK (((NOT is_active) OR ((((result -> 'analysis'::text) ->> 'status'::text) = 'exact'::text) IS TRUE))),
    CONSTRAINT door_range_runs_completion_check CHECK ((((result IS NOT NULL) OR (error IS NOT NULL)) = (completed_at IS NOT NULL))),
    CONSTRAINT door_range_runs_generation_check CHECK ((generation > 0))
);

COMMENT ON TABLE public.door_range_runs IS 'A reserved attempt whose complete result can replace one registered query.';

ALTER TABLE public.door_range_runs ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.door_range_runs_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.door_range_snapshots (
    run_id bigint NOT NULL,
    document jsonb NOT NULL,
    content_hash text NOT NULL,
    CONSTRAINT door_range_snapshots_version_check CHECK ((((jsonb_typeof(document) = 'object'::text) AND ((document -> 'schema_version'::text) = '1'::jsonb)) IS TRUE))
);

COMMENT ON TABLE public.door_range_snapshots IS 'Immutable arithmetic facts captured before a range worker starts.';

CREATE TABLE public.door_region_attempts (
    query_id bigint NOT NULL,
    run_id bigint NOT NULL,
    checked_at timestamp with time zone NOT NULL,
    captured_at timestamp with time zone,
    version_id smallint,
    snapshot_digest text,
    result jsonb,
    published boolean NOT NULL,
    retired boolean NOT NULL,
    CONSTRAINT door_region_attempts_outcome_check CHECK (((retired AND (result IS NULL) AND (snapshot_digest IS NULL) AND published) OR ((NOT retired) AND (result IS NOT NULL) AND (snapshot_digest IS NOT NULL)))),
    CONSTRAINT door_region_attempts_published_check CHECK (((NOT published) OR retired OR (((result ->> 'status'::text) = 'exact'::text) IS TRUE)))
);

COMMENT ON TABLE public.door_region_attempts IS 'Immutable regional result or failure for a door record query in a computation run.';

CREATE TABLE public.door_region_queries (
    id bigint NOT NULL,
    identity_key text NOT NULL,
    identity_document jsonb NOT NULL,
    retired boolean NOT NULL,
    checked_at timestamp with time zone NOT NULL,
    latest_run_id bigint NOT NULL,
    published_run_id bigint,
    latest_fingerprint text,
    published_fingerprint text
);

COMMENT ON TABLE public.door_region_queries IS 'The latest check and publication for a door record query across opening sizes.';

ALTER TABLE public.door_region_queries ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.door_region_queries_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.door_region_snapshots (
    digest text NOT NULL,
    document jsonb NOT NULL
);

COMMENT ON TABLE public.door_region_snapshots IS 'Content-addressed arithmetic inputs shared by regional publications.';

CREATE TABLE public.door_span_holders (
    record_id bigint NOT NULL,
    build_id bigint NOT NULL
);

COMMENT ON TABLE public.door_span_holders IS 'A build that wins at least one opening of a current span record.';

CREATE TABLE public.door_span_records (
    id bigint NOT NULL,
    query_id bigint NOT NULL,
    shape text NOT NULL,
    size integer,
    depth integer NOT NULL,
    title_parts jsonb NOT NULL,
    result jsonb NOT NULL,
    formulas jsonb NOT NULL,
    version_id smallint,
    changed_at timestamp with time zone NOT NULL,
    retired boolean NOT NULL,
    CONSTRAINT door_span_records_depth_check CHECK ((depth >= 1)),
    CONSTRAINT door_span_records_size_check CHECK ((((shape = ANY (ARRAY['height'::text, 'width'::text])) AND (size >= 1)) OR ((shape = ANY (ARRAY['square'::text, 'any'::text])) AND (size IS NULL))))
);

COMMENT ON TABLE public.door_span_records IS 'A smallest-door record over many openings, such as every 3 high door, within a region query.

The row and its ID stay when the record retires, so links keep working and it can return.';

COMMENT ON COLUMN public.door_span_records.result IS 'The last exact comparison, kept while later ones fail.';

COMMENT ON COLUMN public.door_span_records.formulas IS 'The opening and volume formulas of each winning variant.';

COMMENT ON COLUMN public.door_span_records.version_id IS 'The release the doors were compared at; null for all-time.';

ALTER TABLE public.door_span_records ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.door_span_records_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.doors (
    build_id bigint NOT NULL,
    orientation text,
    parameterization jsonb,
    CONSTRAINT doors_parameterization_version_check CHECK (((parameterization IS NULL) OR (((jsonb_typeof(parameterization) = 'object'::text) AND ((parameterization -> 'schema_version'::text) = '1'::jsonb)) IS TRUE)))
);

COMMENT ON TABLE public.doors IS 'A door build with specific dimensions and timing information.';

CREATE TABLE public.edit_operations (
    id uuid NOT NULL,
    actor text NOT NULL,
    fingerprint bytea NOT NULL,
    revisions jsonb NOT NULL,
    changed boolean NOT NULL,
    final boolean NOT NULL,
    created_at timestamp with time zone NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    review_vote_id bigint,
    CONSTRAINT edit_operations_fingerprint_length CHECK ((octet_length(fingerprint) = 32))
);

CREATE TABLE public.entrances (
    build_id bigint NOT NULL,
    door_width integer,
    door_height integer,
    door_depth integer,
    opening_time bigint,
    closing_time bigint,
    opening_visible_time bigint,
    closing_visible_time bigint,
    opening_reset_time bigint,
    closing_reset_time bigint,
    opening_time_approximate boolean DEFAULT false NOT NULL,
    closing_time_approximate boolean DEFAULT false NOT NULL,
    opening_visible_time_approximate boolean DEFAULT false NOT NULL,
    closing_visible_time_approximate boolean DEFAULT false NOT NULL,
    opening_reset_time_approximate boolean DEFAULT false NOT NULL,
    closing_reset_time_approximate boolean DEFAULT false NOT NULL,
    CONSTRAINT entrances_closing_reset_time_precision CHECK (((NOT closing_reset_time_approximate) OR (closing_reset_time IS NOT NULL))),
    CONSTRAINT entrances_closing_time_precision CHECK (((NOT closing_time_approximate) OR (closing_time IS NOT NULL))),
    CONSTRAINT entrances_closing_visible_time_precision CHECK (((NOT closing_visible_time_approximate) OR (closing_visible_time IS NOT NULL))),
    CONSTRAINT entrances_opening_reset_time_precision CHECK (((NOT opening_reset_time_approximate) OR (opening_reset_time IS NOT NULL))),
    CONSTRAINT entrances_opening_time_precision CHECK (((NOT opening_time_approximate) OR (opening_time IS NOT NULL))),
    CONSTRAINT entrances_opening_visible_time_precision CHECK (((NOT opening_visible_time_approximate) OR (opening_visible_time IS NOT NULL)))
);

COMMENT ON TABLE public.entrances IS 'An entrance build.';

CREATE TABLE public.error_reports (
    id uuid NOT NULL,
    correlation_id text NOT NULL,
    reference text NOT NULL,
    occurred_at timestamp with time zone NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    surface text NOT NULL,
    origin text,
    exception_type text NOT NULL,
    message text NOT NULL,
    error_code text,
    traceback text NOT NULL,
    context jsonb NOT NULL,
    log_tail jsonb NOT NULL,
    work_lost boolean DEFAULT false NOT NULL,
    failed_at text,
    release text
);

COMMENT ON TABLE public.error_reports IS 'One unexpected failure, retained so the reference its user was shown can be resolved.';

COMMENT ON COLUMN public.error_reports.correlation_id IS 'The full correlation ID, as it appears in logs and the Request-Id response header.';

COMMENT ON COLUMN public.error_reports.reference IS 'Short reference shown to the user, usually the first 12 correlation-ID characters.

References are not unique. Multiple failures can share a correlation ID, and
different IDs can share a prefix; lookup also returns a match count.';

COMMENT ON COLUMN public.error_reports.occurred_at IS 'When the failure was captured.';

COMMENT ON COLUMN public.error_reports.expires_at IS 'When the report stops appearing in lookups and becomes eligible for deletion.';

COMMENT ON COLUMN public.error_reports.surface IS 'Which transport failed: an application command, a view callback, a route, a worker job.';

COMMENT ON COLUMN public.error_reports.origin IS 'What started the failed work: a command, a screen''s control, a route, a job or a logger.';

COMMENT ON COLUMN public.error_reports.exception_type IS 'Qualified name of the raised exception class.';

COMMENT ON COLUMN public.error_reports.message IS 'The exception''s string form, available to callers authorized to read diagnostic details.';

COMMENT ON COLUMN public.error_reports.error_code IS 'The application ErrorCode, when the failure carried one.';

COMMENT ON COLUMN public.error_reports.traceback IS 'Rendered traceback, truncated from the front so the frames nearest the failure survive.';

COMMENT ON COLUMN public.error_reports.context IS 'Diagnostic context supplied by the caller; the storage service does not redact it.';

COMMENT ON COLUMN public.error_reports.log_tail IS 'What the process logged under this correlation ID before failing, oldest first.';

COMMENT ON COLUMN public.error_reports.work_lost IS 'Whether this failure permanently abandoned work, as a dead-lettered job does.';

COMMENT ON COLUMN public.error_reports.failed_at IS 'The application source line that failed, as `path:line in function`.';

COMMENT ON COLUMN public.error_reports.release IS 'The commit the failing process was built from. Absent outside release images.';

CREATE TABLE public.extenders (
    build_id bigint NOT NULL,
    orientation text,
    extension_length integer,
    extender_type text,
    extension_time bigint,
    retraction_time bigint,
    extension_reset_time bigint,
    retraction_reset_time bigint,
    extension_time_approximate boolean DEFAULT false NOT NULL,
    retraction_time_approximate boolean DEFAULT false NOT NULL,
    extension_reset_time_approximate boolean DEFAULT false NOT NULL,
    retraction_reset_time_approximate boolean DEFAULT false NOT NULL
);

COMMENT ON TABLE public.extenders IS 'An extender build.';

CREATE TABLE public.generic_vote_role_weights (
    vote_session_id bigint NOT NULL,
    role_id bigint NOT NULL,
    multiplier double precision NOT NULL,
    CONSTRAINT generic_vote_role_weights_multiplier_check CHECK (((multiplier > (0)::double precision) AND (multiplier <> 'Infinity'::double precision) AND (multiplier <> 'NaN'::double precision)))
);

COMMENT ON TABLE public.generic_vote_role_weights IS 'A role multiplier one server poll was created with.';

CREATE TABLE public.generic_vote_sessions (
    vote_session_id bigint NOT NULL,
    guild_id bigint,
    question text NOT NULL,
    visibility text NOT NULL,
    deadline timestamp with time zone NOT NULL,
    scope text DEFAULT 'guild'::text NOT NULL,
    voting_ended_at timestamp with time zone,
    retry_at timestamp with time zone,
    count_revision integer DEFAULT 0 NOT NULL,
    count_attempts integer DEFAULT 0 NOT NULL,
    unreadable_cards jsonb DEFAULT '[]'::jsonb NOT NULL,
    review_history jsonb DEFAULT '[]'::jsonb NOT NULL,
    publication_channel_id bigint,
    publication_guild_id bigint,
    CONSTRAINT generic_vote_sessions_network_guild_check CHECK (((scope = 'guild'::text) OR (guild_id IS NULL))),
    CONSTRAINT generic_vote_sessions_publication_destination_check CHECK (((publication_channel_id IS NULL) = (publication_guild_id IS NULL))),
    CONSTRAINT generic_vote_sessions_scope_check CHECK ((scope = ANY (ARRAY['guild'::text, 'network'::text]))),
    CONSTRAINT generic_vote_sessions_visibility_check CHECK ((visibility = ANY (ARRAY['anonymous_live'::text, 'visible_live'::text, 'anonymous_hidden'::text])))
);

COMMENT ON TABLE public.generic_vote_sessions IS 'Metadata for a user-created generic poll.';

COMMENT ON COLUMN public.generic_vote_sessions.guild_id IS 'The guild a server poll belongs to, whose roles weigh its ballots; network polls have none.';

COMMENT ON COLUMN public.generic_vote_sessions.scope IS 'Whether publication is limited to the owning guild or spans configured vote channels.';

CREATE TABLE public.guild_vote_emojis (
    guild_id bigint NOT NULL,
    kind text NOT NULL,
    identifier text NOT NULL,
    emoji text NOT NULL,
    choice text NOT NULL,
    label text,
    "position" smallint NOT NULL,
    CONSTRAINT guild_vote_emojis_choice_check CHECK ((choice = ANY (ARRAY['approve'::text, 'deny'::text, 'generic'::text]))),
    CONSTRAINT guild_vote_emojis_kind_check CHECK ((kind = ANY (ARRAY['build'::text, 'build_edit'::text, 'delete_log'::text, 'generic'::text])))
);

COMMENT ON TABLE public.guild_vote_emojis IS 'One ordered emoji in a guild/session-kind preset.';

CREATE TABLE public.guild_vote_role_weights (
    guild_id bigint NOT NULL,
    kind text NOT NULL,
    role_id bigint NOT NULL,
    multiplier double precision NOT NULL,
    CONSTRAINT guild_vote_role_weights_kind_check CHECK ((kind = ANY (ARRAY['build'::text, 'build_edit'::text, 'delete_log'::text, 'generic'::text]))),
    CONSTRAINT guild_vote_role_weights_multiplier_check CHECK (((multiplier > (0)::double precision) AND (multiplier <> 'Infinity'::double precision) AND (multiplier <> 'NaN'::double precision)))
);

COMMENT ON TABLE public.guild_vote_role_weights IS 'A role multiplier scoped to one guild and session kind. New server polls start from the generic ones.';

CREATE TABLE public.idempotency_requests (
    id uuid NOT NULL,
    idempotency_key text NOT NULL,
    request_fingerprint bytea NOT NULL,
    method text NOT NULL,
    route text NOT NULL,
    state text DEFAULT 'in_progress'::text NOT NULL,
    response_status smallint,
    response_headers jsonb,
    response_body_ciphertext bytea,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    completed_at timestamp with time zone,
    expires_at timestamp with time zone NOT NULL,
    response_body_key_id text,
    response_body_nonce bytea,
    caller text NOT NULL,
    CONSTRAINT idempotency_requests_method_check CHECK ((method = ANY (ARRAY['POST'::text, 'PUT'::text, 'PATCH'::text, 'DELETE'::text]))),
    CONSTRAINT idempotency_requests_response_state_check CHECK ((((state = 'in_progress'::text) AND (response_status IS NULL) AND (response_headers IS NULL) AND (response_body_ciphertext IS NULL) AND (response_body_key_id IS NULL) AND (response_body_nonce IS NULL) AND (completed_at IS NULL)) OR ((state = 'completed'::text) AND (response_status IS NOT NULL) AND (response_headers IS NOT NULL) AND (response_body_ciphertext IS NOT NULL) AND (response_body_key_id IS NOT NULL) AND (response_body_nonce IS NOT NULL) AND (completed_at IS NOT NULL)))),
    CONSTRAINT idempotency_requests_state_check CHECK ((state = ANY (ARRAY['in_progress'::text, 'completed'::text])))
);

COMMENT ON TABLE public.idempotency_requests IS 'One caller-scoped mutation reservation and its completed HTTP response.';

COMMENT ON COLUMN public.idempotency_requests.caller IS 'The server-derived caller namespace a key is reserved in.';

CREATE TABLE public.image_mirror_host_cooldowns (
    host text NOT NULL,
    retry_at timestamp with time zone NOT NULL
);

CREATE TABLE public.impersonated_edits (
    operation_id uuid NOT NULL,
    use_id uuid NOT NULL,
    revisions jsonb NOT NULL
);

COMMENT ON TABLE public.impersonated_edits IS 'Committed edit and resource revisions retained with the operator audit.';

CREATE TABLE public.impersonation_sessions (
    id uuid NOT NULL,
    operator_id integer NOT NULL,
    target_id integer NOT NULL,
    target_discord_id bigint,
    binding text NOT NULL,
    reason text NOT NULL,
    created_at timestamp with time zone NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    revoked_at timestamp with time zone
);

COMMENT ON TABLE public.impersonation_sessions IS 'A debugging session bound to its operator''s authenticated entry point.';

CREATE TABLE public.impersonation_uses (
    id uuid NOT NULL,
    session_id uuid NOT NULL,
    operation text NOT NULL,
    created_at timestamp with time zone NOT NULL,
    commits integer NOT NULL
);

COMMENT ON TABLE public.impersonation_uses IS 'An authorized impersonated operation tied to its originating session.';

CREATE TABLE public.media_artifact_publications (
    object_key text NOT NULL,
    upload_id uuid NOT NULL,
    claim_token uuid NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    renewed_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT media_artifact_publications_expiry_after_creation CHECK ((expires_at > created_at))
);

COMMENT ON TABLE public.media_artifact_publications IS 'A crash-recoverable lease protecting one claim''s in-flight object publication.';

ALTER TABLE public.media_artifacts ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.media_artifacts_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.media_draft_references (
    draft_id uuid NOT NULL,
    upload_id uuid NOT NULL,
    discarded boolean DEFAULT false NOT NULL
);

COMMENT ON TABLE public.media_draft_references IS 'One independently discardable draft reference to a shared processing job.';

CREATE TABLE public.media_normalization_jobs (
    upload_id uuid NOT NULL,
    status text DEFAULT 'pending'::text NOT NULL,
    available_at timestamp with time zone DEFAULT now() NOT NULL,
    claimed_at timestamp with time zone,
    claim_token uuid,
    attempts integer DEFAULT 0 NOT NULL,
    completed_at timestamp with time zone,
    dead_at timestamp with time zone,
    discarded_at timestamp with time zone,
    last_error text,
    CONSTRAINT media_normalization_jobs_attempts_nonnegative CHECK ((attempts >= 0)),
    CONSTRAINT media_normalization_jobs_claim_complete CHECK (((claimed_at IS NULL) = (claim_token IS NULL))),
    CONSTRAINT media_normalization_jobs_state_shape CHECK ((((status = 'pending'::text) AND (claimed_at IS NULL) AND (claim_token IS NULL) AND (completed_at IS NULL) AND (dead_at IS NULL) AND (discarded_at IS NULL)) OR ((status = 'claimed'::text) AND (claimed_at IS NOT NULL) AND (claim_token IS NOT NULL) AND (completed_at IS NULL) AND (dead_at IS NULL) AND (discarded_at IS NULL)) OR ((status = 'completed'::text) AND (claimed_at IS NULL) AND (claim_token IS NULL) AND (completed_at IS NOT NULL) AND (dead_at IS NULL) AND (discarded_at IS NULL)) OR ((status = 'dead'::text) AND (claimed_at IS NULL) AND (claim_token IS NULL) AND (completed_at IS NULL) AND (dead_at IS NOT NULL) AND (discarded_at IS NULL)) OR ((status = 'discarded'::text) AND (claimed_at IS NULL) AND (claim_token IS NULL) AND (completed_at IS NULL) AND (dead_at IS NULL) AND (discarded_at IS NOT NULL)))),
    CONSTRAINT media_normalization_jobs_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'claimed'::text, 'completed'::text, 'dead'::text, 'discarded'::text])))
);

COMMENT ON TABLE public.media_normalization_jobs IS 'A processing request retained after completion, failure, or discard for cleanup and retries.';

CREATE TABLE public.messages (
    guild_id bigint,
    channel_id bigint,
    id bigint NOT NULL,
    content text,
    author_id bigint NOT NULL,
    created_at timestamp with time zone,
    observed_at timestamp with time zone DEFAULT now() NOT NULL,
    edited_at timestamp with time zone,
    deleted_at timestamp with time zone
);

COMMENT ON TABLE public.messages IS 'A Discord message the bot has seen.

One row per Discord message, holding only what is true about the message itself.
Why it matters is expressed by the tables that reference it: `discord_posts` for
the messages the bot owns and renders, `build_source_messages` for the ones a
build was inferred from.';

COMMENT ON COLUMN public.messages.guild_id IS 'The guild the message was sent in, or NULL in DMs.';

COMMENT ON COLUMN public.messages.id IS 'The Discord snowflake. Never generated here; the message exists before the row.';

COMMENT ON COLUMN public.messages.content IS 'Retained for build inference and authorized correction review.';

COMMENT ON COLUMN public.messages.created_at IS 'When Discord created the message, denormalised from the snowflake.';

COMMENT ON COLUMN public.messages.observed_at IS 'When the bot first recorded this message.';

COMMENT ON COLUMN public.messages.edited_at IS 'When `content` was last refreshed from a Discord edit.';

COMMENT ON COLUMN public.messages.deleted_at IS 'When Discord reported deletion. The deletion handler retains this row and its content.';

CREATE TABLE public.minecraft_paper_installations (
    id uuid NOT NULL,
    owner_account_id integer NOT NULL,
    label text NOT NULL,
    secret_hash bytea NOT NULL,
    credential_version integer DEFAULT 1 NOT NULL,
    public_profile_enabled boolean DEFAULT false NOT NULL,
    public_display_name text,
    public_address text,
    public_description text,
    public_website_url text,
    sponsor_opt_in boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    rotated_at timestamp with time zone,
    revoked_at timestamp with time zone,
    CONSTRAINT minecraft_paper_installations_address_length CHECK (((public_address IS NULL) OR ((char_length(public_address) >= 1) AND (char_length(public_address) <= 255)))),
    CONSTRAINT minecraft_paper_installations_description_length CHECK (((public_description IS NULL) OR ((char_length(public_description) >= 1) AND (char_length(public_description) <= 500)))),
    CONSTRAINT minecraft_paper_installations_display_name_length CHECK (((public_display_name IS NULL) OR ((char_length(public_display_name) >= 1) AND (char_length(public_display_name) <= 80)))),
    CONSTRAINT minecraft_paper_installations_label_length CHECK (((char_length(label) >= 1) AND (char_length(label) <= 80))),
    CONSTRAINT minecraft_paper_installations_secret_hash_length CHECK ((octet_length(secret_hash) = 32)),
    CONSTRAINT minecraft_paper_installations_sponsor_requires_public CHECK (((NOT sponsor_opt_in) OR public_profile_enabled)),
    CONSTRAINT minecraft_paper_installations_version_positive CHECK ((credential_version >= 1)),
    CONSTRAINT minecraft_paper_installations_website_length CHECK (((public_website_url IS NULL) OR ((char_length(public_website_url) >= 1) AND (char_length(public_website_url) <= 2048))))
);

COMMENT ON TABLE public.minecraft_paper_installations IS 'An account-owned Paper installation with a non-recoverable credential.';

CREATE TABLE public.minecraft_player_challenges (
    id uuid NOT NULL,
    device_code_hash bytea NOT NULL,
    user_code_hash bytea NOT NULL,
    origin text NOT NULL,
    java_uuid uuid NOT NULL,
    installation_id uuid,
    installation_credential_version integer,
    pkce_s256_challenge text,
    created_at timestamp with time zone NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    approved_by_account_id integer,
    approved_at timestamp with time zone,
    exchanged_at timestamp with time zone,
    revoked_at timestamp with time zone,
    CONSTRAINT minecraft_player_challenges_approval_complete CHECK (((approved_by_account_id IS NULL) = (approved_at IS NULL))),
    CONSTRAINT minecraft_player_challenges_device_hash_length CHECK ((octet_length(device_code_hash) = 32)),
    CONSTRAINT minecraft_player_challenges_exchange_requires_approval CHECK (((exchanged_at IS NULL) OR (approved_at IS NOT NULL))),
    CONSTRAINT minecraft_player_challenges_expiry_after_creation CHECK ((expires_at > created_at)),
    CONSTRAINT minecraft_player_challenges_origin_binding CHECK ((((origin = 'paper'::text) AND (installation_id IS NOT NULL) AND (installation_credential_version IS NOT NULL) AND (pkce_s256_challenge IS NULL)) OR ((origin = 'fabric'::text) AND (installation_id IS NULL) AND (installation_credential_version IS NULL) AND (pkce_s256_challenge IS NOT NULL)))),
    CONSTRAINT minecraft_player_challenges_origin_check CHECK ((origin = ANY (ARRAY['paper'::text, 'fabric'::text]))),
    CONSTRAINT minecraft_player_challenges_pkce_format CHECK (((pkce_s256_challenge IS NULL) OR (pkce_s256_challenge ~ '^[A-Za-z0-9_-]{43}$'::text))),
    CONSTRAINT minecraft_player_challenges_user_hash_length CHECK ((octet_length(user_code_hash) = 32))
);

COMMENT ON TABLE public.minecraft_player_challenges IS 'A short-lived device flow storing only hashes of both bearer codes.';

CREATE TABLE public.minecraft_player_grants (
    id uuid NOT NULL,
    challenge_id uuid NOT NULL,
    token_hash bytea NOT NULL,
    account_id integer NOT NULL,
    java_uuid uuid NOT NULL,
    origin text NOT NULL,
    installation_id uuid,
    installation_credential_version integer,
    issued_at timestamp with time zone NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    revoked_at timestamp with time zone,
    CONSTRAINT minecraft_player_grants_expiry_after_issue CHECK ((expires_at > issued_at)),
    CONSTRAINT minecraft_player_grants_origin_binding CHECK ((((origin = 'paper'::text) AND (installation_id IS NOT NULL) AND (installation_credential_version IS NOT NULL)) OR ((origin = 'fabric'::text) AND (installation_id IS NULL) AND (installation_credential_version IS NULL)))),
    CONSTRAINT minecraft_player_grants_origin_check CHECK ((origin = ANY (ARRAY['paper'::text, 'fabric'::text]))),
    CONSTRAINT minecraft_player_grants_token_hash_length CHECK ((octet_length(token_hash) = 32))
);

COMMENT ON TABLE public.minecraft_player_grants IS 'A short-lived origin- and identity-bound player bearer grant.';

CREATE TABLE public.notification_deliveries (
    id bigint NOT NULL,
    notification_id bigint NOT NULL,
    account_id integer NOT NULL,
    generation bigint DEFAULT 1 NOT NULL,
    nonce uuid DEFAULT gen_random_uuid() NOT NULL,
    available_at timestamp with time zone DEFAULT now() NOT NULL,
    claimed_at timestamp with time zone,
    claim_token uuid,
    attempts integer DEFAULT 0 NOT NULL,
    sent_at timestamp with time zone,
    dead_at timestamp with time zone,
    last_error text,
    subscription_ids bigint[],
    CONSTRAINT notification_deliveries_attempts_nonnegative CHECK ((attempts >= 0)),
    CONSTRAINT notification_deliveries_claim_complete CHECK (((claimed_at IS NULL) = (claim_token IS NULL))),
    CONSTRAINT notification_deliveries_generation_positive CHECK ((generation > 0))
);

COMMENT ON TABLE public.notification_deliveries IS 'A queued Discord DM retained across retries and after successful or terminal delivery.';

ALTER TABLE public.notification_deliveries ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.notification_deliveries_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.notification_profiles (
    account_id integer NOT NULL,
    web_enabled boolean DEFAULT false NOT NULL,
    dm_enabled boolean DEFAULT false NOT NULL,
    dm_suspended_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    revision bigint DEFAULT 1 NOT NULL,
    CONSTRAINT notification_profiles_revision_positive CHECK ((revision > 0))
);

COMMENT ON TABLE public.notification_profiles IS 'Channel preferences for an account. Consent is recorded on the account itself.';

CREATE TABLE public.notification_subscriptions (
    id bigint NOT NULL,
    account_id integer NOT NULL,
    kind text NOT NULL,
    creator_id uuid,
    filter jsonb,
    enabled boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    record_id bigint,
    record_scope text,
    search_query text,
    CONSTRAINT notification_subscriptions_creator_complete CHECK (((kind = 'creator'::text) = (creator_id IS NOT NULL))),
    CONSTRAINT notification_subscriptions_filter_complete CHECK (((kind = 'record_filter'::text) = (filter IS NOT NULL))),
    CONSTRAINT notification_subscriptions_kind_check CHECK ((kind = ANY (ARRAY['creator'::text, 'record'::text, 'record_filter'::text, 'build_search'::text]))),
    CONSTRAINT notification_subscriptions_record_complete CHECK (((kind = 'record'::text) = (record_id IS NOT NULL))),
    CONSTRAINT notification_subscriptions_record_scope_complete CHECK (((record_id IS NULL) = (record_scope IS NULL))),
    CONSTRAINT notification_subscriptions_search_complete CHECK (((kind = 'build_search'::text) = (search_query IS NOT NULL)))
);

COMMENT ON TABLE public.notification_subscriptions IS 'A creator, exact record, or structured record-filter subscription.';

COMMENT ON COLUMN public.notification_subscriptions.record_scope IS 'all_time, an alias name or a release ID; set for record follows.';

ALTER TABLE public.notification_subscriptions ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.notification_subscriptions_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.notifications (
    id bigint NOT NULL,
    account_id integer NOT NULL,
    event_id bigint NOT NULL,
    source_key text NOT NULL,
    kind text NOT NULL,
    payload jsonb DEFAULT '{}'::jsonb NOT NULL,
    web_visible boolean NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    read_at timestamp with time zone,
    revision bigint DEFAULT 1 NOT NULL,
    CONSTRAINT notifications_kind_check CHECK ((kind = ANY (ARRAY['build_confirmed'::text, 'build_denied'::text, 'creator_build_confirmed'::text, 'draft_shared'::text, 'record_gained'::text, 'record_retired'::text, 'staff_build_submitted'::text, 'search_match'::text, 'case_update'::text, 'staff_case_reply'::text, 'claim_resolved'::text]))),
    CONSTRAINT notifications_revision_positive CHECK ((revision > 0))
);

COMMENT ON TABLE public.notifications IS 'An event-derived message for one recipient, shared by the web inbox and DM delivery.';

ALTER TABLE public.notifications ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.notifications_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.oauth_states (
    state text NOT NULL,
    code_verifier text NOT NULL,
    redirect_to text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    provider text NOT NULL,
    locale text
);

COMMENT ON TABLE public.oauth_states IS 'One-time OAuth PKCE state shared across API replicas.';

COMMENT ON COLUMN public.oauth_states.provider IS 'The namespace this state was minted for; the callback refuses a mismatch.';

CREATE TABLE public.official_tag_syncs (
    revision text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

COMMENT ON TABLE public.official_tag_syncs IS 'A revision of the official tag definitions that a deploy applied, newest by `created_at`.';

CREATE TABLE public.other_builds (
    build_id bigint NOT NULL
);

COMMENT ON TABLE public.other_builds IS 'A build which does not fit one of the structured catalogue categories.';

CREATE TABLE public.permission_audit_log (
    id bigint NOT NULL,
    action text NOT NULL,
    actor_account_id integer,
    subject_kind text,
    subject_id bigint,
    subject_guild_id bigint,
    pattern text,
    role_id integer,
    scope_guild_id bigint,
    effect smallint,
    expires_at timestamp with time zone,
    reason text,
    details jsonb,
    at timestamp with time zone DEFAULT now() NOT NULL
);

COMMENT ON TABLE public.permission_audit_log IS 'An append-only record of one permission mutation.

Written in the same transaction as the change it describes. The repository
exposes no update or delete path for this table.';

COMMENT ON COLUMN public.permission_audit_log.action IS 'Mutation name, such as `grant`, `revoke`, `role_create`, or `role_include`.';

COMMENT ON COLUMN public.permission_audit_log.reason IS 'Reason for the change; the service requires one for a forbid grant.';

ALTER TABLE public.permission_audit_log ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.permission_audit_log_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.permission_epoch (
    id smallint NOT NULL,
    version bigint DEFAULT 1 NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT permission_epoch_singleton CHECK ((id = 1))
);

COMMENT ON TABLE public.permission_epoch IS 'A shared counter used to invalidate permission caches.

Database triggers increment the counter and send `NOTIFY squid_permissions`
after permission changes. Watchers poll the counter and use notifications
to refresh sooner.';

CREATE TABLE public.permission_grants (
    id bigint NOT NULL,
    pattern text NOT NULL,
    effect smallint NOT NULL,
    granted_by_account_id integer,
    subject_account_id integer,
    subject_role_id bigint,
    subject_guild_id bigint,
    scope_guild_id bigint,
    expires_at timestamp with time zone,
    granted_at timestamp with time zone DEFAULT now() NOT NULL,
    reason text,
    CONSTRAINT permission_grants_effect_check CHECK ((effect = ANY (ARRAY[1, '-1'::integer, '-2'::integer]))),
    CONSTRAINT permission_grants_one_subject CHECK ((num_nonnulls(subject_account_id, subject_role_id) = 1)),
    CONSTRAINT permission_grants_role_subject_has_guild CHECK (((subject_role_id IS NULL) OR (subject_guild_id IS NOT NULL))),
    CONSTRAINT permission_grants_role_subject_stays_home CHECK (((subject_role_id IS NULL) OR (scope_guild_id IS NULL) OR (scope_guild_id = subject_guild_id)))
);

COMMENT ON TABLE public.permission_grants IS 'A direct allow, deny or forbid attached to an account or a Discord role.';

COMMENT ON COLUMN public.permission_grants.granted_by_account_id IS 'Account that issued the grant, or None for a system operation.';

COMMENT ON COLUMN public.permission_grants.subject_role_id IS 'A Discord role snowflake, when the rule is attached to a role.';

COMMENT ON COLUMN public.permission_grants.subject_guild_id IS 'The guild the subject Discord role lives in.';

COMMENT ON COLUMN public.permission_grants.scope_guild_id IS 'Guild where the grant applies, or None for all guilds. Guild-scoped grants cannot satisfy global nodes.';

ALTER TABLE public.permission_grants ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.permission_grants_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.permission_role_assignments (
    id bigint NOT NULL,
    role_id integer NOT NULL,
    granted_by_account_id integer,
    subject_account_id integer,
    subject_role_id bigint,
    subject_guild_id bigint,
    scope_guild_id bigint,
    expires_at timestamp with time zone,
    granted_at timestamp with time zone DEFAULT now() NOT NULL,
    reason text,
    CONSTRAINT permission_role_assignments_one_subject CHECK ((num_nonnulls(subject_account_id, subject_role_id) = 1)),
    CONSTRAINT permission_role_assignments_role_subject_has_guild CHECK (((subject_role_id IS NULL) OR (subject_guild_id IS NOT NULL))),
    CONSTRAINT permission_role_assignments_role_subject_stays_home CHECK (((subject_role_id IS NULL) OR (scope_guild_id IS NULL) OR (scope_guild_id = subject_guild_id)))
);

COMMENT ON TABLE public.permission_role_assignments IS 'A role held by an account or by everyone with a Discord role.';

COMMENT ON COLUMN public.permission_role_assignments.granted_by_account_id IS 'Account that issued the assignment, or None for a system operation.';

ALTER TABLE public.permission_role_assignments ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.permission_role_assignments_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.permission_role_includes (
    role_id integer NOT NULL,
    included_role_id integer NOT NULL,
    added_by_account_id integer,
    added_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT permission_role_includes_no_self_include CHECK ((role_id <> included_role_id))
);

COMMENT ON TABLE public.permission_role_includes IS 'A composition edge: one role including another''s patterns.';

CREATE TABLE public.permission_role_patterns (
    role_id integer NOT NULL,
    pattern text NOT NULL,
    mode smallint NOT NULL,
    added_by_account_id integer,
    added_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT permission_role_patterns_mode_check CHECK ((mode = ANY (ARRAY[1, '-1'::integer])))
);

COMMENT ON TABLE public.permission_role_patterns IS 'One included or excluded pattern in a role.

Exclusions remove matching nodes from this role''s contribution without denying
those nodes when another role or direct rule grants them.';

COMMENT ON COLUMN public.permission_role_patterns.pattern IS 'A node name, a `*`/`**` wildcard, or an `@tag` selector.';

COMMENT ON COLUMN public.permission_role_patterns.mode IS '1 to include or -1 to exclude; a role stores one mode for each pattern.';

CREATE TABLE public.permission_roles (
    id integer NOT NULL,
    slug text NOT NULL,
    name text NOT NULL,
    description text,
    guild_id bigint,
    builtin_key text,
    rank integer DEFAULT 0 NOT NULL,
    protected boolean DEFAULT false NOT NULL,
    created_by_account_id integer,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    withdrawn boolean DEFAULT false NOT NULL,
    CONSTRAINT permission_roles_builtin_is_global CHECK (((builtin_key IS NULL) OR (guild_id IS NULL))),
    CONSTRAINT permission_roles_slug_format CHECK ((slug ~ '^[a-z][a-z0-9-]{1,31}$'::text))
);

COMMENT ON TABLE public.permission_roles IS 'A named bundle of permission patterns and management settings.

Built-in pattern lists live in code. Stored patterns supplement those lists,
while this row supplies the assignment target, rank, and display metadata.';

COMMENT ON COLUMN public.permission_roles.slug IS 'Stable handle used in commands, unique within the owning guild.';

COMMENT ON COLUMN public.permission_roles.name IS 'Display name.';

COMMENT ON COLUMN public.permission_roles.guild_id IS 'The guild owning this role, or NULL for a global one.';

COMMENT ON COLUMN public.permission_roles.builtin_key IS 'Identifies a role whose patterns are defined in code rather than here.';

COMMENT ON COLUMN public.permission_roles.rank IS 'Management rank used to decide who may edit the role. It does not affect permission resolution.';

COMMENT ON COLUMN public.permission_roles.protected IS 'Refuses structural edits from anyone but the bot owner.';

ALTER TABLE public.permission_roles ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.permission_roles_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.profile_clear_audit (
    operation_id uuid NOT NULL,
    account_id integer NOT NULL,
    actor_account_id integer NOT NULL,
    revision bigint NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

COMMENT ON TABLE public.profile_clear_audit IS 'Retain staff attribution without retaining the removed profile content.';

CREATE TABLE public.public_account_redirects (
    retired_public_account_id uuid NOT NULL,
    target_account_id integer NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

COMMENT ON TABLE public.public_account_redirects IS 'Permanent redirect from a merged public creator identifier.';

CREATE TABLE public.record_categories (
    id bigint NOT NULL,
    build_kind text NOT NULL,
    edition text NOT NULL,
    door_size text,
    door_width integer,
    door_height integer,
    door_depth integer,
    extender_length integer,
    orientation text NOT NULL,
    type_ids bigint[] NOT NULL,
    type_names text[] NOT NULL,
    restriction_ids bigint[] NOT NULL,
    restriction_values jsonb NOT NULL,
    catalogue_order text GENERATED ALWAYS AS ((((lpad((cardinality(restriction_ids))::text, 10, '0'::text) || lpad(COALESCE((COALESCE(door_width, extender_length))::text, '9999999999'::text), 10, '0'::text)) || lpad(COALESCE((door_height)::text, '9999999999'::text), 10, '0'::text)) || lpad((COALESCE(door_depth, 1))::text, 10, '0'::text))) STORED
);

COMMENT ON TABLE public.record_categories IS 'One record category identity, stored as columns.';

COMMENT ON COLUMN public.record_categories.type_names IS 'Legacy extender types stored by name; empty when `type_ids` names them.';

COMMENT ON COLUMN public.record_categories.restriction_values IS '`[tag_id, operator, value]` triples, in `CategoryIdentity.restriction_values` order.';

COMMENT ON COLUMN public.record_categories.catalogue_order IS 'Fewer restrictions first, then smaller openings or lengths; fixed width for string cursors.';

ALTER TABLE public.record_categories ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.record_categories_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.record_category_memberships (
    id bigint NOT NULL,
    build_kind text NOT NULL,
    version_id smallint,
    build_ids bigint[] NOT NULL,
    category_id bigint NOT NULL
);

COMMENT ON TABLE public.record_category_memberships IS 'Build IDs at the last publication of a scoped category, including deleted builds awaiting recomputation.';

ALTER TABLE public.record_category_memberships ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.record_category_memberships_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.record_computation_runs (
    id bigint NOT NULL,
    rules_revision_id bigint NOT NULL,
    build_kind text NOT NULL,
    started_at timestamp with time zone DEFAULT now() NOT NULL,
    completed_at timestamp with time zone DEFAULT now() NOT NULL,
    "full" boolean DEFAULT false NOT NULL,
    input_generation bigint NOT NULL,
    CONSTRAINT record_computation_runs_build_kind_check CHECK ((build_kind = ANY (ARRAY['door'::text, 'entrance'::text, 'extender'::text, 'utility'::text])))
);

COMMENT ON TABLE public.record_computation_runs IS 'One published batch of one build kind; results and drift name the run that wrote them.';

ALTER TABLE public.record_computation_runs ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.record_computation_runs_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.record_drift (
    id bigint NOT NULL,
    run_id bigint NOT NULL,
    title_id bigint NOT NULL,
    detected_at timestamp with time zone DEFAULT now() NOT NULL,
    published jsonb NOT NULL,
    computed jsonb NOT NULL,
    version_id smallint
);

COMMENT ON TABLE public.record_drift IS 'A title''s scope a backstop recompute changed although no queued change explained it.';

COMMENT ON COLUMN public.record_drift.published IS 'Holders, gaps and members before the backstop; empty for a retired record.';

COMMENT ON COLUMN public.record_drift.computed IS 'The same facts as the backstop computed them; empty when it retired the record.';

COMMENT ON COLUMN public.record_drift.version_id IS 'The release that differed; null for all-time.';

ALTER TABLE public.record_drift ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.record_drift_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.record_headlines (
    build_id bigint NOT NULL,
    title_id bigint NOT NULL
);

COMMENT ON TABLE public.record_headlines IS 'Titles a build holds now without holding a broader one, in some scope.';

CREATE TABLE public.record_input_generations (
    build_kind text NOT NULL,
    generation bigint DEFAULT 1 NOT NULL,
    frontier_baselined boolean DEFAULT false NOT NULL,
    CONSTRAINT record_input_generations_generation_check CHECK ((generation >= 0)),
    CONSTRAINT record_input_generations_kind_check CHECK ((build_kind = ANY (ARRAY['door'::text, 'extender'::text, 'entrance'::text, 'utility'::text])))
);

COMMENT ON TABLE public.record_input_generations IS 'A permanent per-kind counter changed atomically with record invalidation.';

CREATE TABLE public.record_listing_revisions (
    source text NOT NULL,
    revision uuid DEFAULT gen_random_uuid() NOT NULL
);

COMMENT ON TABLE public.record_listing_revisions IS 'A source table''s revision for cached record catalogue reads.';

CREATE TABLE public.record_recompute_queue (
    id bigint NOT NULL,
    scope_key text NOT NULL,
    build_kind text NOT NULL,
    build_id bigint,
    reasons jsonb DEFAULT '[]'::jsonb NOT NULL,
    enqueued_at timestamp with time zone DEFAULT now() NOT NULL,
    attempts integer DEFAULT 0 NOT NULL,
    claimed_at timestamp with time zone,
    last_error text,
    available_at timestamp with time zone DEFAULT now() NOT NULL,
    claim_token uuid,
    target text DEFAULT 'kind'::text NOT NULL,
    title_id bigint,
    CONSTRAINT record_recompute_queue_attempts_nonnegative CHECK ((attempts >= 0)),
    CONSTRAINT record_recompute_queue_build_kind_check CHECK ((build_kind = ANY (ARRAY['door'::text, 'entrance'::text, 'extender'::text, 'utility'::text]))),
    CONSTRAINT record_recompute_queue_claim_complete CHECK (((claimed_at IS NULL) = (claim_token IS NULL))),
    CONSTRAINT record_recompute_queue_target_check CHECK (((target = ANY (ARRAY['kind'::text, 'backstop'::text, 'build'::text, 'record'::text])) AND ((build_id IS NOT NULL) = (target = 'build'::text)) AND ((title_id IS NOT NULL) = (target = 'record'::text))))
);

COMMENT ON TABLE public.record_recompute_queue IS 'A durable request to recompute what one change affects.

`scope_key` deduplicates requests: the kind alone for a whole-kind
recompute, otherwise the kind and target, such as `door:build:12`.';

COMMENT ON COLUMN public.record_recompute_queue.available_at IS 'Earliest next claim time; retry backoff advances it without changing the enqueue time.';

COMMENT ON COLUMN public.record_recompute_queue.claim_token IS 'Token identifying the current claim, cleared when new work replaces it.

Completion and failure updates match this token to preserve work enqueued
or reclaimed after the worker started.';

ALTER TABLE public.record_recompute_queue ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.record_recompute_queue_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.record_timeline_current (
    id bigint NOT NULL,
    title_id bigint NOT NULL,
    outcome_id bigint NOT NULL,
    releases int4multirange,
    category_id bigint NOT NULL,
    criterion text NOT NULL,
    CONSTRAINT record_timeline_current_releases CHECK ((NOT isempty(releases)))
);

COMMENT ON TABLE public.record_timeline_current IS 'Current outcomes include builds whose completion date is unknown.';

ALTER TABLE public.record_timeline_current ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.record_timeline_current_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.record_timeline_outcome_builds (
    outcome_id bigint NOT NULL,
    build_id bigint NOT NULL,
    tied boolean NOT NULL
);

COMMENT ON TABLE public.record_timeline_outcome_builds IS 'A build that holds or ties an outcome, so a build''s results can be found.';

COMMENT ON COLUMN public.record_timeline_outcome_builds.tied IS 'Whether the build ties the holders rather than holding.';

CREATE TABLE public.record_timeline_outcomes (
    id bigint NOT NULL,
    digest bytea NOT NULL,
    payload jsonb NOT NULL
);

COMMENT ON TABLE public.record_timeline_outcomes IS 'One distinct record result shared across periods and releases.';

ALTER TABLE public.record_timeline_outcomes ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.record_timeline_outcomes_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.record_timeline_periods (
    id bigint NOT NULL,
    title_id bigint NOT NULL,
    outcome_id bigint NOT NULL,
    held_during tstzrange NOT NULL,
    releases int4multirange,
    CONSTRAINT record_timeline_periods_bounds CHECK ((((releases IS NULL) OR (NOT isempty(releases))) AND (NOT isempty(held_during)) AND lower_inc(held_during) AND (NOT upper_inc(held_during))))
);

COMMENT ON TABLE public.record_timeline_periods IS 'An outcome during a holder period for a set of exact version IDs.';

ALTER TABLE public.record_timeline_periods ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.record_timeline_periods_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.record_timeline_publications (
    id bigint NOT NULL,
    title_id bigint NOT NULL,
    run_id bigint,
    published_at timestamp with time zone NOT NULL,
    gains_holder boolean DEFAULT false NOT NULL
);

COMMENT ON TABLE public.record_timeline_publications IS 'A snapshot of the releases and outcomes shown for a title.';

ALTER TABLE public.record_timeline_publications ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.record_timeline_publications_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.record_timeline_published_outcomes (
    id bigint NOT NULL,
    publication_id bigint NOT NULL,
    outcome_id bigint NOT NULL,
    releases int4multirange,
    CONSTRAINT record_timeline_published_outcomes_releases CHECK ((NOT isempty(releases)))
);

COMMENT ON TABLE public.record_timeline_published_outcomes IS 'One outcome shared by the releases inside an archived publication.';

ALTER TABLE public.record_timeline_published_outcomes ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.record_timeline_published_outcomes_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.record_timeline_titles (
    id bigint NOT NULL,
    build_kind text NOT NULL,
    edition text NOT NULL,
    base_title text NOT NULL,
    fingerprint bytea NOT NULL,
    input_generation bigint,
    category_id bigint NOT NULL
);

COMMENT ON TABLE public.record_timeline_titles IS 'One criterion and category shared by an edition''s release timelines.';

COMMENT ON COLUMN public.record_timeline_titles.id IS 'Titles that existed before the merge keep their all-time record''s ID.';

COMMENT ON COLUMN public.record_timeline_titles.fingerprint IS 'A digest of the title''s periods, empty while it has none.';

COMMENT ON COLUMN public.record_timeline_titles.input_generation IS 'The input generation that last published the title''s category; older batches leave it alone.';

ALTER TABLE public.record_timeline_titles ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.record_timeline_titles_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.record_version_aliases (
    edition text NOT NULL,
    name text NOT NULL,
    version_id smallint,
    CONSTRAINT record_version_aliases_edition_check CHECK ((edition = ANY (ARRAY['Java'::text, 'Bedrock'::text]))),
    CONSTRAINT record_version_aliases_name_check CHECK (((name ~ '^[a-z][a-z0-9_-]{0,63}$'::text) AND (name <> 'all_time'::text))),
    CONSTRAINT record_version_aliases_target_check CHECK (((version_id IS NOT NULL) OR (name = 'up_to_date'::text)))
);

COMMENT ON TABLE public.record_version_aliases IS 'Edition-specific shortcuts to concrete releases.';

CREATE TABLE public.rules_revisions (
    id bigint NOT NULL,
    rules_source_digest text NOT NULL,
    ranking_version text NOT NULL,
    title_format_version text NOT NULL,
    activated_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

COMMENT ON TABLE public.rules_revisions IS 'The rules source, ranking implementation and title format used for a catalogue publication.';

COMMENT ON COLUMN public.rules_revisions.rules_source_digest IS 'Pinned digest identifying the rules source adopted for this revision.';

COMMENT ON COLUMN public.rules_revisions.ranking_version IS 'Manually advanced when eligibility or ranking changes.';

COMMENT ON COLUMN public.rules_revisions.title_format_version IS 'Manually advanced when catalogue title generation changes.';

ALTER TABLE public.rules_revisions ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.rules_revisions_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.runtime_setting_changes (
    id bigint NOT NULL,
    actor_account_id integer,
    changed_at timestamp with time zone DEFAULT now() NOT NULL,
    before jsonb NOT NULL,
    after jsonb NOT NULL
);

COMMENT ON TABLE public.runtime_setting_changes IS 'An administrator''s committed change, including before and after snapshots.';

COMMENT ON COLUMN public.runtime_setting_changes.actor_account_id IS 'Internal account that made the edit; retained as null if that account is deleted.';

CREATE SEQUENCE public.runtime_setting_changes_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.runtime_setting_changes_id_seq OWNED BY public.runtime_setting_changes.id;

CREATE TABLE public.runtime_settings (
    id integer NOT NULL,
    welcome_forward_chance double precision NOT NULL,
    welcome_enabled boolean NOT NULL,
    redstoner_enabled boolean NOT NULL,
    build_vote_pass_threshold smallint NOT NULL,
    build_vote_fail_threshold smallint NOT NULL,
    delete_vote_pass_threshold smallint NOT NULL,
    delete_vote_fail_threshold smallint NOT NULL,
    notification_retention_days integer NOT NULL,
    redstoner_starboard_author_id bigint NOT NULL,
    redstoner_starboard_channel_id bigint NOT NULL,
    redstoner_role_id bigint NOT NULL,
    redstoner_corner_channel_id bigint NOT NULL,
    redstoner_announcement_channel_id bigint NOT NULL,
    welcome_channel_id bigint NOT NULL,
    welcome_relay_channel_id bigint NOT NULL,
    version_tracker_channel_id bigint NOT NULL,
    build_log_channel_ids bigint[] NOT NULL,
    revision bigint DEFAULT 1 NOT NULL,
    title_baseline bigint[] DEFAULT '{}'::bigint[] NOT NULL,
    case_forum_channel_ids bigint[] DEFAULT '{}'::bigint[] NOT NULL,
    case_staff_role_ids bigint[] DEFAULT '{}'::bigint[] NOT NULL,
    changes_response_days integer DEFAULT 30 NOT NULL,
    build_vote_quorum smallint DEFAULT 5 NOT NULL,
    delete_vote_quorum smallint DEFAULT 3 NOT NULL,
    build_vote_staff_days smallint DEFAULT 7 NOT NULL,
    CONSTRAINT runtime_settings_chance CHECK (((welcome_forward_chance >= (0)::double precision) AND (welcome_forward_chance <= (1)::double precision))),
    CONSTRAINT runtime_settings_changes_response CHECK (((changes_response_days >= 1) AND (changes_response_days <= 365))),
    CONSTRAINT runtime_settings_retention CHECK (((notification_retention_days >= 1) AND (notification_retention_days <= 3650))),
    CONSTRAINT runtime_settings_revision_positive CHECK ((revision > 0)),
    CONSTRAINT runtime_settings_singleton CHECK ((id = 1)),
    CONSTRAINT runtime_settings_thresholds CHECK (((build_vote_pass_threshold > 0) AND (build_vote_fail_threshold < 0) AND (delete_vote_pass_threshold > 0) AND (delete_vote_fail_threshold < 0))),
    CONSTRAINT runtime_settings_vote_closure CHECK (((build_vote_quorum > 0) AND (delete_vote_quorum > 0) AND ((build_vote_staff_days >= 1) AND (build_vote_staff_days <= 365))))
);

COMMENT ON TABLE public.runtime_settings IS 'Singleton containing global defaults and owner-guild community routing.';

CREATE TABLE public.saved_filters (
    id uuid NOT NULL,
    account_id integer NOT NULL,
    listing character varying(7) NOT NULL,
    name text NOT NULL,
    filter jsonb NOT NULL,
    is_default boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT saved_filters_listing_check CHECK (listing IN ('builds', 'records')),
    CONSTRAINT saved_filters_name_length CHECK (((length(btrim(name)) >= 1) AND (length(btrim(name)) <= 80)))
);

COMMENT ON TABLE public.saved_filters IS 'A named filter an account keeps for the builds or records listing.';

COMMENT ON COLUMN public.saved_filters.is_default IS 'Whether the website''s link to the listing opens this filter.';

CREATE TABLE public.schematic_files (
    sha256 text NOT NULL,
    byte_size integer NOT NULL,
    source_format text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    object_key text NOT NULL,
    CONSTRAINT schematic_files_object_key_check CHECK ((object_key = ((('schematics/'::text || "left"(sha256, 2)) || '/'::text) || sha256))),
    CONSTRAINT schematic_files_size_bounded CHECK (((byte_size > 0) AND (byte_size <= 16777216)))
);

COMMENT ON TABLE public.schematic_files IS 'Relational metadata for a content-addressed schematic artifact.';

COMMENT ON COLUMN public.schematic_files.sha256 IS 'Lowercase hex SHA-256 of the object payload, and the identity of this row.';

COMMENT ON COLUMN public.schematic_files.byte_size IS 'Object payload size used to bound downloads.';

COMMENT ON COLUMN public.schematic_files.source_format IS 'The format the content sniffer identified, e.g. `litematic`.';

CREATE TABLE public.schematic_jobs (
    id bigint NOT NULL,
    operation text NOT NULL,
    params jsonb NOT NULL,
    input_keys text[] NOT NULL,
    result jsonb,
    result_object_key text,
    attempts integer DEFAULT 0 NOT NULL,
    available_at timestamp with time zone DEFAULT now() NOT NULL,
    claimed_at timestamp with time zone,
    completed_at timestamp with time zone,
    dead_at timestamp with time zone,
    expires_at timestamp with time zone,
    last_error text,
    error_kind text,
    error_context jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    claim_token uuid,
    result_object_keys text[] DEFAULT '{}'::text[] NOT NULL,
    CONSTRAINT schematic_jobs_attempts_nonnegative CHECK ((attempts >= 0)),
    CONSTRAINT schematic_jobs_claim_complete CHECK (((claimed_at IS NULL) = (claim_token IS NULL))),
    CONSTRAINT schematic_jobs_operation_check CHECK ((operation = ANY (ARRAY['capabilities'::text, 'analyze'::text, 'convert'::text, 'compare'::text, 'render'::text, 'render_video'::text, 'simulate'::text, 'autostack'::text]))),
    CONSTRAINT schematic_jobs_single_terminal_state CHECK (((completed_at IS NULL) OR (dead_at IS NULL)))
);

COMMENT ON TABLE public.schematic_jobs IS 'A durable native-engine request whose result remains available until retention expires.

Claim tokens reject stale worker updates. Binary output objects are retained alongside the row
for cleanup; input objects can be shared by multiple jobs.';

COMMENT ON COLUMN public.schematic_jobs.claim_token IS 'Token that must still match when the claiming worker records its outcome.';

COMMENT ON COLUMN public.schematic_jobs.result_object_keys IS 'Result objects registered by worker claims, retained until job expiry.';

CREATE SEQUENCE public.schematic_jobs_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.schematic_jobs_id_seq OWNED BY public.schematic_jobs.id;

CREATE TABLE public.schematic_preview_objects (
    object_key text NOT NULL,
    byte_size bigint NOT NULL,
    sha256 text,
    ready_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    last_seen_at timestamp with time zone DEFAULT now() NOT NULL,
    cleanup_claimed_at timestamp with time zone,
    cleanup_claim_token uuid,
    CONSTRAINT schematic_preview_objects_cleanup_claim_pair CHECK (((cleanup_claimed_at IS NULL) = (cleanup_claim_token IS NULL))),
    CONSTRAINT schematic_preview_objects_sha256_check CHECK (((sha256 IS NULL) OR (sha256 ~ '^[0-9a-f]{64}$'::text))),
    CONSTRAINT schematic_preview_objects_size_positive CHECK ((byte_size > 0))
);

COMMENT ON TABLE public.schematic_preview_objects IS 'Durable upload and cleanup state for one generated preview object.';

COMMENT ON COLUMN public.schematic_preview_objects.cleanup_claimed_at IS 'When cleanup reserved this unreferenced object for deletion.';

COMMENT ON COLUMN public.schematic_preview_objects.cleanup_claim_token IS 'Token required to finish cleanup; its presence prevents reuse or publication.';

CREATE TABLE public.schematic_render_queue (
    build_id bigint NOT NULL,
    enqueued_at timestamp with time zone DEFAULT now() NOT NULL,
    claimed_at timestamp with time zone,
    dead_at timestamp with time zone,
    attempts integer DEFAULT 0 NOT NULL,
    last_error text,
    available_at timestamp with time zone DEFAULT now() NOT NULL,
    claim_token uuid,
    CONSTRAINT schematic_render_queue_attempts_nonnegative CHECK ((attempts >= 0)),
    CONSTRAINT schematic_render_queue_claim_complete CHECK (((claimed_at IS NULL) = (claim_token IS NULL)))
);

COMMENT ON TABLE public.schematic_render_queue IS 'A durable request to render and publish one build''s primary schematic.';

COMMENT ON COLUMN public.schematic_render_queue.available_at IS 'Earliest time a worker may claim this job, including retry backoff.';

COMMENT ON COLUMN public.schematic_render_queue.claim_token IS 'Token that must still match when the claiming worker records its outcome.';

CREATE TABLE public.schematic_renders (
    id bigint NOT NULL,
    build_schematic_id bigint NOT NULL,
    recipe_hash text NOT NULL,
    url text NOT NULL,
    width integer NOT NULL,
    height integer NOT NULL,
    byte_size integer NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    object_key text,
    CONSTRAINT schematic_renders_sizes_positive CHECK (((width > 0) AND (height > 0) AND (byte_size > 0)))
);

COMMENT ON TABLE public.schematic_renders IS 'A replaceable preview artifact keyed by the complete rendering recipe.';

COMMENT ON COLUMN public.schematic_renders.recipe_hash IS 'Hash of the source and pack digests, framing, schematic dimensions, and analyzer version.';

CREATE SEQUENCE public.schematic_renders_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.schematic_renders_id_seq OWNED BY public.schematic_renders.id;

CREATE TABLE public.search_documents (
    id bigint NOT NULL,
    resource_kind text NOT NULL,
    source_key text NOT NULL,
    title text NOT NULL,
    subtitle text,
    description text,
    status text,
    normalized_title text NOT NULL,
    document_data jsonb DEFAULT '{}'::jsonb NOT NULL,
    source_hash text NOT NULL,
    embedding public.vector(1536),
    embedding_model text,
    refreshed_at timestamp with time zone DEFAULT now() NOT NULL,
    heading_terms text[] DEFAULT '{}'::text[] NOT NULL,
    search_vector tsvector NOT NULL,
    embedding_text text DEFAULT ''::text NOT NULL,
    embedding_hash text NOT NULL,
    catalogue_order text
);

COMMENT ON TABLE public.search_documents IS 'A searchable resource: what one search result shows, and the vector that finds it.

Display columns and `document_data` render the hit. Every searchable fact is
a SearchValue row; `search_vector` and `heading_terms` are derived from those
rows when the document is written, for fast recall and ranking.';

COMMENT ON COLUMN public.search_documents.normalized_title IS 'Normalized title and subtitle, for title order and suggestions.';

COMMENT ON COLUMN public.search_documents.source_hash IS 'Digest of the whole document, to skip rewriting it unchanged.';

COMMENT ON COLUMN public.search_documents.heading_terms IS 'Distinct sorted terms of the title and subtitle, to recognize a query that names the heading.';

COMMENT ON COLUMN public.search_documents.embedding_hash IS 'Digest of embedding_text; the embedding is kept while it matches.';

COMMENT ON COLUMN public.search_documents.catalogue_order IS 'A record''s category catalogue order, so record listings can page through an index.';

ALTER TABLE public.search_documents ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.search_documents_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.search_embedding_queue (
    document_id bigint NOT NULL,
    source_hash text NOT NULL,
    enqueued_at timestamp with time zone DEFAULT now() NOT NULL,
    attempts integer DEFAULT 0 NOT NULL,
    claimed_at timestamp with time zone,
    last_error text,
    dead_at timestamp with time zone,
    available_at timestamp with time zone DEFAULT now() NOT NULL,
    claim_token uuid,
    CONSTRAINT search_embedding_queue_attempts_nonnegative CHECK ((attempts >= 0)),
    CONSTRAINT search_embedding_queue_claim_complete CHECK (((claimed_at IS NULL) = (claim_token IS NULL)))
);

COMMENT ON TABLE public.search_embedding_queue IS 'A durable request to embed a search document whose embedding text changed.';

COMMENT ON COLUMN public.search_embedding_queue.available_at IS 'Earliest time a worker may claim this item; retries move it into the future.';

COMMENT ON COLUMN public.search_embedding_queue.claim_token IS 'Token generated for the current claim; stale workers cannot acknowledge a newer claim.';

CREATE TABLE public.search_projection_queue (
    id bigint NOT NULL,
    resource_kind text NOT NULL,
    source_key text NOT NULL,
    action text DEFAULT 'upsert'::text NOT NULL,
    enqueued_at timestamp with time zone DEFAULT now() NOT NULL,
    attempts integer DEFAULT 0 NOT NULL,
    claimed_at timestamp with time zone,
    last_error text,
    dead_at timestamp with time zone,
    available_at timestamp with time zone DEFAULT now() NOT NULL,
    claim_token uuid,
    CONSTRAINT search_projection_queue_action_check CHECK ((action = ANY (ARRAY['upsert'::text, 'delete'::text]))),
    CONSTRAINT search_projection_queue_attempts_nonnegative CHECK ((attempts >= 0)),
    CONSTRAINT search_projection_queue_claim_complete CHECK (((claimed_at IS NULL) = (claim_token IS NULL)))
);

COMMENT ON TABLE public.search_projection_queue IS 'A durable request to refresh or delete a projected search resource.';

COMMENT ON COLUMN public.search_projection_queue.available_at IS 'Earliest time a worker may claim this item; retries move it into the future.';

COMMENT ON COLUMN public.search_projection_queue.claim_token IS 'Token generated for the current claim; stale workers cannot acknowledge a newer claim.';

ALTER TABLE public.search_projection_queue ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.search_projection_queue_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.search_terms (
    term text NOT NULL,
    grams text[] NOT NULL
);

COMMENT ON TABLE public.search_terms IS 'A term that some document has contained, so queries can find close spellings of a word.

Rows are only added. A term no document still contains matches nothing, so it costs
nothing but a row.';

CREATE TABLE public.search_values (
    document_id bigint NOT NULL,
    field_name text NOT NULL,
    ordinal smallint DEFAULT 0 NOT NULL,
    holder_build_id bigint,
    text_value text,
    normalized_text text,
    term_vector tsvector,
    numeric_value numeric,
    timestamp_value timestamp with time zone,
    boolean_value boolean,
    locale text,
    unit_sequence text,
    CONSTRAINT search_values_one_value_check CHECK ((num_nonnulls(text_value, numeric_value, timestamp_value, boolean_value) = 1)),
    CONSTRAINT search_values_text_forms_check CHECK ((((text_value IS NULL) = (normalized_text IS NULL)) AND ((text_value IS NULL) = (term_vector IS NULL))))
);

COMMENT ON TABLE public.search_values IS 'One typed value of a document''s field, such as one of a build''s creators.

Text values keep their original text for display and highlighting, a
normalized form for keyword comparisons, and a vector of their terms for
word and phrase matches scoped to the field. Record holder values carry the
holder''s build ID, so a clause can be matched against a single holder.';

CREATE TABLE public.server_settings (
    server_id bigint NOT NULL,
    smallest_channel_id bigint,
    fastest_channel_id bigint,
    first_channel_id bigint,
    builds_channel_id bigint,
    voting_channel_id bigint,
    in_server boolean DEFAULT true NOT NULL,
    locale text,
    revision bigint DEFAULT 1 NOT NULL,
    CONSTRAINT server_settings_revision_positive CHECK ((revision > 0))
);

COMMENT ON TABLE public.server_settings IS 'Settings for a Discord server.';

COMMENT ON COLUMN public.server_settings.locale IS 'Admin-configured language override, e.g. "en" or "zh-CN". Falls back to Discord''s guild/user locale when unset.';

CREATE TABLE public.starboard_emojis (
    starboard_id bigint NOT NULL,
    emoji text NOT NULL,
    direction text NOT NULL,
    multiplier double precision DEFAULT 1.0 NOT NULL,
    "position" smallint NOT NULL,
    CONSTRAINT starboard_emojis_direction_check CHECK ((direction = ANY (ARRAY['up'::text, 'down'::text]))),
    CONSTRAINT starboard_emojis_emoji_check CHECK ((btrim(emoji) <> ''::text)),
    CONSTRAINT starboard_emojis_multiplier_check CHECK (((multiplier > (0)::double precision) AND (multiplier <> 'Infinity'::double precision) AND (multiplier <> 'NaN'::double precision))),
    CONSTRAINT starboard_emojis_position_check CHECK (("position" >= 0))
);

COMMENT ON TABLE public.starboard_emojis IS 'An ordered upvote or downvote emoji for a starboard.';

CREATE TABLE public.starboard_entries (
    starboard_id bigint NOT NULL,
    origin_message_id bigint NOT NULL,
    score double precision DEFAULT 0.0 NOT NULL,
    raw_count integer DEFAULT 0 NOT NULL
);

COMMENT ON TABLE public.starboard_entries IS 'Current vote totals for one source message on one starboard.';

CREATE TABLE public.starboard_origin_messages (
    id bigint NOT NULL,
    author_is_bot boolean NOT NULL,
    is_nsfw boolean DEFAULT false NOT NULL,
    has_image boolean DEFAULT false NOT NULL,
    seen_at timestamp with time zone DEFAULT now() NOT NULL
);

COMMENT ON TABLE public.starboard_origin_messages IS 'A source message that has been evaluated by at least one starboard.';

CREATE TABLE public.starboard_role_multipliers (
    starboard_id bigint NOT NULL,
    role_id bigint NOT NULL,
    multiplier double precision NOT NULL,
    CONSTRAINT starboard_role_multipliers_multiplier_check CHECK (((multiplier > (0)::double precision) AND (multiplier <> 'Infinity'::double precision) AND (multiplier <> 'NaN'::double precision)))
);

COMMENT ON TABLE public.starboard_role_multipliers IS 'A role multiplier scoped to one starboard.';

CREATE TABLE public.starboard_sources (
    starboard_id bigint NOT NULL,
    guild_id bigint NOT NULL,
    channel_id bigint DEFAULT 0 NOT NULL,
    approved_by bigint,
    approved_at timestamp with time zone
);

COMMENT ON TABLE public.starboard_sources IS 'A guild or channel whose messages feed a starboard.';

COMMENT ON COLUMN public.starboard_sources.channel_id IS 'Source channel ID, or zero to include every channel in the source guild.';

CREATE TABLE public.starboard_votes (
    starboard_id bigint NOT NULL,
    origin_message_id bigint NOT NULL,
    user_id bigint NOT NULL,
    emoji text NOT NULL,
    direction text NOT NULL,
    weight double precision NOT NULL,
    target_author_id bigint NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT starboard_votes_direction_check CHECK ((direction = ANY (ARRAY['up'::text, 'down'::text]))),
    CONSTRAINT starboard_votes_weight_check CHECK (((weight > (0)::double precision) AND (weight <> 'Infinity'::double precision) AND (weight <> 'NaN'::double precision)))
);

COMMENT ON TABLE public.starboard_votes IS 'One member''s current weighted reaction to one message on one starboard.';

CREATE TABLE public.starboards (
    id bigint NOT NULL,
    guild_id bigint NOT NULL,
    channel_id bigint NOT NULL,
    name text NOT NULL,
    enabled boolean DEFAULT true NOT NULL,
    required double precision DEFAULT 3.0 NOT NULL,
    required_remove double precision DEFAULT 0.0 NOT NULL,
    self_vote boolean DEFAULT false NOT NULL,
    allow_bots boolean DEFAULT false NOT NULL,
    require_image boolean DEFAULT false NOT NULL,
    min_age_seconds integer DEFAULT 0 NOT NULL,
    max_age_seconds integer DEFAULT 0 NOT NULL,
    autoreact_upvote boolean DEFAULT true NOT NULL,
    autoreact_downvote boolean DEFAULT true NOT NULL,
    remove_invalid_reactions boolean DEFAULT false NOT NULL,
    link_edits boolean DEFAULT true NOT NULL,
    link_deletes boolean DEFAULT true NOT NULL,
    display_emoji text DEFAULT '⭐'::text NOT NULL,
    colour integer DEFAULT 4415105 NOT NULL,
    jump_to_message boolean DEFAULT true NOT NULL,
    attachments_list boolean DEFAULT true NOT NULL,
    replied_to boolean DEFAULT true NOT NULL,
    ping_author boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    revision bigint DEFAULT 1 NOT NULL,
    archived boolean DEFAULT false NOT NULL,
    CONSTRAINT starboards_age_check CHECK (((min_age_seconds >= 0) AND (max_age_seconds >= 0) AND ((max_age_seconds = 0) OR (min_age_seconds <= max_age_seconds)))),
    CONSTRAINT starboards_colour_check CHECK (((colour >= 0) AND (colour <= 16777215))),
    CONSTRAINT starboards_name_check CHECK ((btrim(name) <> ''::text)),
    CONSTRAINT starboards_revision_positive CHECK ((revision > 0)),
    CONSTRAINT starboards_thresholds_check CHECK (((required > required_remove) AND (required <> 'Infinity'::double precision) AND (required <> '-Infinity'::double precision) AND (required <> 'NaN'::double precision) AND (required_remove <> 'Infinity'::double precision) AND (required_remove <> '-Infinity'::double precision) AND (required_remove <> 'NaN'::double precision)))
);

COMMENT ON TABLE public.starboards IS 'A named weighted-message board owned by one Discord guild.';

COMMENT ON COLUMN public.starboards.required IS 'Score at or above which an unposted entry qualifies for publication.';

COMMENT ON COLUMN public.starboards.required_remove IS 'Score at or below which an existing entry no longer qualifies for publication.';

COMMENT ON COLUMN public.starboards.allow_bots IS 'Whether messages authored by bots may qualify; this does not authorize bot voters.';

COMMENT ON COLUMN public.starboards.max_age_seconds IS 'Maximum source-message age in seconds; zero disables the upper age limit.';

COMMENT ON COLUMN public.starboards.archived IS 'Hidden boards retain their ID and revision through creation undo and final deletion.';

ALTER TABLE public.starboards ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.starboards_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.submission_draft_changes (
    id bigint NOT NULL,
    draft_id uuid NOT NULL,
    actor_account_id integer NOT NULL,
    base_revision integer NOT NULL,
    resulting_revision integer NOT NULL,
    client_instance_id text NOT NULL,
    idempotency_key text NOT NULL,
    operations jsonb NOT NULL,
    applied_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT submission_draft_changes_base_revision_nonnegative CHECK ((base_revision >= 0)),
    CONSTRAINT submission_draft_changes_has_operations CHECK ((jsonb_array_length(operations) > 0)),
    CONSTRAINT submission_draft_changes_revision_sequence CHECK ((resulting_revision = (base_revision + 1)))
);

COMMENT ON TABLE public.submission_draft_changes IS 'An immutable accepted field-operation batch used for retries and audit.';

ALTER TABLE public.submission_draft_changes ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.submission_draft_changes_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.submission_draft_editors (
    draft_id uuid NOT NULL,
    account_id integer NOT NULL,
    added_at timestamp with time zone DEFAULT now() NOT NULL
);

COMMENT ON TABLE public.submission_draft_editors IS 'An account the draft owner invited to edit answers; the owner itself is on the draft.';

CREATE TABLE public.submission_draft_schematics (
    draft_id uuid NOT NULL,
    source_id uuid NOT NULL,
    is_primary boolean DEFAULT false NOT NULL,
    discarded boolean DEFAULT false NOT NULL,
    CONSTRAINT submission_draft_schematics_discarded_primary_check CHECK (((NOT discarded) OR (NOT is_primary)))
);

COMMENT ON TABLE public.submission_draft_schematics IS 'One draft''s retained schematic reference and explicit primary selection.';

CREATE TABLE public.submission_drafts (
    id uuid NOT NULL,
    owner_account_id integer NOT NULL,
    schema_id text NOT NULL,
    schema_revision integer NOT NULL,
    category text NOT NULL,
    revision integer DEFAULT 0 NOT NULL,
    status text DEFAULT 'editing'::text NOT NULL,
    answers jsonb NOT NULL,
    origin text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    expires_at timestamp with time zone,
    source_installation_id uuid,
    preparation_issues jsonb DEFAULT '[]'::jsonb NOT NULL,
    preparation_retry_at timestamp with time zone,
    inferred boolean DEFAULT false NOT NULL,
    submission_actor_account_id integer,
    source_issues jsonb DEFAULT '[]'::jsonb NOT NULL,
    source_files jsonb DEFAULT '[]'::jsonb NOT NULL,
    source_messages jsonb DEFAULT '[]'::jsonb NOT NULL,
    inference_run_id uuid,
    edit_source jsonb,
    preparation_attempt uuid,
    predecessor_id bigint,
    iteration_note text,
    CONSTRAINT submission_drafts_expiry_after_creation CHECK ((expires_at > created_at)),
    CONSTRAINT submission_drafts_inference_origin_check CHECK (((NOT inferred) OR (origin = 'discord'::text))),
    CONSTRAINT submission_drafts_installation_requires_paper CHECK (((source_installation_id IS NULL) OR (origin = 'paper'::text))),
    CONSTRAINT submission_drafts_iteration_check CHECK ((((predecessor_id IS NULL) AND (iteration_note IS NULL)) OR ((predecessor_id IS NOT NULL) AND (iteration_note IS NOT NULL) AND ((length(btrim(iteration_note)) >= 1) AND (length(btrim(iteration_note)) <= 500))))),
    CONSTRAINT submission_drafts_origin_check CHECK ((origin = ANY (ARRAY['discord'::text, 'web'::text, 'cli'::text, 'paper'::text, 'fabric'::text]))),
    CONSTRAINT submission_drafts_preparation_issues_array CHECK ((jsonb_typeof(preparation_issues) = 'array'::text)),
    CONSTRAINT submission_drafts_revision_nonnegative CHECK ((revision >= 0)),
    CONSTRAINT submission_drafts_schema_revision_positive CHECK ((schema_revision > 0)),
    CONSTRAINT submission_drafts_status_check CHECK ((status = ANY (ARRAY['editing'::text, 'processing'::text, 'needs_attention'::text, 'submitted'::text, 'expired'::text])))
);

COMMENT ON TABLE public.submission_drafts IS 'The compact current state of an account-owned submission draft.';

COMMENT ON COLUMN public.submission_drafts.expires_at IS 'When an unsubmitted draft expires; null for ingested drafts, which wait for staff indefinitely.';

COMMENT ON COLUMN public.submission_drafts.source_installation_id IS 'Server-derived Paper installation retained independently of credential generations.';

CREATE TABLE public.submission_finalization_inputs (
    job_id uuid NOT NULL,
    payload jsonb NOT NULL,
    payload_sha256 text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT submission_finalization_inputs_payload_object_check CHECK ((jsonb_typeof(payload) = 'object'::text)),
    CONSTRAINT submission_finalization_inputs_payload_sha256_check CHECK ((payload_sha256 ~ '^[0-9a-f]{64}$'::text))
);

COMMENT ON TABLE public.submission_finalization_inputs IS 'Original normalized input retained independently of mutable execution state.';

CREATE TABLE public.submission_finalization_jobs (
    id uuid NOT NULL,
    draft_id uuid NOT NULL,
    draft_revision integer NOT NULL,
    payload jsonb,
    payload_sha256 text,
    status text NOT NULL,
    attempts integer DEFAULT 0 NOT NULL,
    available_at timestamp with time zone DEFAULT now() NOT NULL,
    claimed_at timestamp with time zone,
    claim_token uuid,
    claim_expires_at timestamp with time zone,
    completed_at timestamp with time zone,
    attention_at timestamp with time zone,
    dead_at timestamp with time zone,
    last_error text,
    attention_issues jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    attempt_number integer DEFAULT 1 NOT NULL,
    requested_by_account_id integer,
    CONSTRAINT submission_finalization_jobs_attempt_number_positive CHECK ((attempt_number > 0)),
    CONSTRAINT submission_finalization_jobs_attempts_nonnegative CHECK ((attempts >= 0)),
    CONSTRAINT submission_finalization_jobs_payload_sha256_check CHECK (((payload_sha256 IS NULL) OR (payload_sha256 ~ '^[0-9a-f]{64}$'::text))),
    CONSTRAINT submission_finalization_jobs_revision_nonnegative CHECK ((draft_revision >= 0)),
    CONSTRAINT submission_finalization_jobs_state_shape CHECK ((((status = 'pending'::text) AND (payload IS NOT NULL) AND (payload_sha256 IS NOT NULL) AND (claimed_at IS NULL) AND (claim_token IS NULL) AND (claim_expires_at IS NULL) AND (completed_at IS NULL) AND (attention_at IS NULL) AND (dead_at IS NULL) AND (jsonb_array_length(attention_issues) = 0)) OR ((status = 'claimed'::text) AND (payload IS NOT NULL) AND (payload_sha256 IS NOT NULL) AND (claimed_at IS NOT NULL) AND (claim_token IS NOT NULL) AND (claim_expires_at IS NOT NULL) AND (completed_at IS NULL) AND (attention_at IS NULL) AND (dead_at IS NULL) AND (jsonb_array_length(attention_issues) = 0)) OR ((status = 'needs_attention'::text) AND (claimed_at IS NULL) AND (claim_token IS NULL) AND (claim_expires_at IS NULL) AND (completed_at IS NULL) AND (attention_at IS NOT NULL) AND (dead_at IS NULL) AND (jsonb_array_length(attention_issues) > 0)) OR ((status = 'completed'::text) AND (payload IS NOT NULL) AND (payload_sha256 IS NOT NULL) AND (claimed_at IS NULL) AND (claim_token IS NULL) AND (claim_expires_at IS NULL) AND (completed_at IS NOT NULL) AND (attention_at IS NULL) AND (dead_at IS NULL) AND (jsonb_array_length(attention_issues) = 0)) OR ((status = 'dead'::text) AND (payload IS NOT NULL) AND (payload_sha256 IS NOT NULL) AND (claimed_at IS NULL) AND (claim_token IS NULL) AND (claim_expires_at IS NULL) AND (completed_at IS NULL) AND (attention_at IS NULL) AND (dead_at IS NOT NULL) AND (jsonb_array_length(attention_issues) > 0)))),
    CONSTRAINT submission_finalization_jobs_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'claimed'::text, 'needs_attention'::text, 'completed'::text, 'dead'::text])))
);

COMMENT ON TABLE public.submission_finalization_jobs IS 'A finalization attempt retained with its current worker claim and retry count.';

CREATE TABLE public.submission_inference_runs (
    id uuid NOT NULL,
    owner_account_id integer NOT NULL,
    inputs jsonb NOT NULL,
    state text NOT NULL,
    expires_at timestamp with time zone,
    claim_token uuid,
    claim_expires_at timestamp with time zone,
    candidates jsonb NOT NULL,
    CONSTRAINT submission_inference_runs_state_check CHECK ((state = ANY (ARRAY['processing'::text, 'failed'::text, 'completed'::text])))
);

COMMENT ON TABLE public.submission_inference_runs IS 'Private inference inputs, candidate results, and the current expiring worker claim.';

COMMENT ON COLUMN public.submission_inference_runs.expires_at IS 'Null while a candidate still needs a category from staff.';

CREATE TABLE public.submission_revision_proposals (
    id uuid NOT NULL,
    run_id uuid NOT NULL,
    owner_account_id integer NOT NULL,
    requested_by_account_id integer NOT NULL,
    source_message_id bigint NOT NULL,
    spec jsonb NOT NULL,
    build_id integer,
    expected_revision integer,
    before jsonb NOT NULL,
    after jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    approved_by_account_id integer,
    applied_revision integer,
    applied_at timestamp with time zone,
    CONSTRAINT submission_revision_proposals_receipt_check CHECK (((approved_by_account_id IS NULL) = (applied_revision IS NULL))),
    CONSTRAINT submission_revision_proposals_revision_check CHECK (((expected_revision IS NULL) OR (expected_revision >= 0))),
    CONSTRAINT submission_revision_proposals_target_check CHECK (((build_id IS NULL) = (expected_revision IS NULL)))
);

COMMENT ON TABLE public.submission_revision_proposals IS 'A retained inference candidate, review snapshot, and atomic build revision receipt.';

CREATE TABLE public.submission_schematic_sources (
    id uuid NOT NULL,
    owner_account_id integer NOT NULL,
    uploaded_by_account_id integer NOT NULL,
    filename text NOT NULL,
    sha256 text,
    byte_size bigint,
    state text NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    analysis jsonb,
    last_error text,
    CONSTRAINT submission_schematic_sources_ready_check CHECK (((state <> 'ready'::text) OR (analysis IS NOT NULL))),
    CONSTRAINT submission_schematic_sources_sha_check CHECK ((sha256 ~ '^[0-9a-f]{64}$'::text)),
    CONSTRAINT submission_schematic_sources_size_check CHECK (((byte_size IS NULL) OR ((byte_size > 0) AND (byte_size <= 16777216)))),
    CONSTRAINT submission_schematic_sources_state_check CHECK ((state = ANY (ARRAY['uploading'::text, 'pending'::text, 'ready'::text, 'rejected'::text, 'failed'::text, 'deleting'::text, 'deleted'::text]))),
    CONSTRAINT submission_schematic_sources_uploaded_check CHECK (((state <> ALL (ARRAY['pending'::text, 'ready'::text, 'rejected'::text])) OR ((sha256 IS NOT NULL) AND (byte_size IS NOT NULL))))
);

COMMENT ON TABLE public.submission_schematic_sources IS 'Private source bytes tracked before upload and retained until reference-safe deletion.';

CREATE TABLE public.submission_supplied_attachments (
    draft_id uuid NOT NULL,
    source_id uuid NOT NULL,
    filename text NOT NULL,
    kind text NOT NULL,
    status text NOT NULL,
    discarded boolean DEFAULT false NOT NULL,
    history_managed boolean DEFAULT false NOT NULL,
    CONSTRAINT submission_supplied_attachments_kind_check CHECK ((kind = ANY (ARRAY['schematic'::text, 'image'::text, 'video'::text, 'unknown'::text]))),
    CONSTRAINT submission_supplied_attachments_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'ready'::text, 'failed'::text, 'discarded'::text])))
);

COMMENT ON TABLE public.submission_supplied_attachments IS 'A supplied file retained before download and resolved only by registration or explicit discard.';

CREATE SEQUENCE public.submissions_submission_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.submissions_submission_id_seq OWNED BY public.builds.id;

CREATE TABLE public.tag_aliases (
    tag_id bigint NOT NULL,
    alias text NOT NULL,
    normalized_alias text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

COMMENT ON TABLE public.tag_aliases IS 'An alternate display name for a tag.';

CREATE TABLE public.tag_applicabilities (
    tag_id bigint NOT NULL,
    build_kind text NOT NULL
);

COMMENT ON TABLE public.tag_applicabilities IS 'A build kind on which a tag may be used.';

CREATE TABLE public.tag_definitions (
    id bigint NOT NULL,
    stable_key text NOT NULL,
    display_name text NOT NULL,
    normalized_name text NOT NULL,
    query_name text,
    authority text NOT NULL,
    semantic_kind text NOT NULL,
    restriction_type text,
    value_type text NOT NULL,
    record_operator text,
    canonical_unit_key text,
    default_display_unit_key text,
    numeric_step numeric,
    render_template text NOT NULL,
    title_rank smallint,
    moderation_status text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    archived_at timestamp with time zone,
    created_by_account_id integer,
    revision bigint DEFAULT 1 NOT NULL,
    withdrawn boolean DEFAULT false NOT NULL,
    slug text NOT NULL,
    description text,
    rules_anchor text,
    opposite_names text[] DEFAULT '{}'::text[] NOT NULL,
    edition text,
    pattern_group text,
    previous_meanings jsonb DEFAULT '[]'::jsonb NOT NULL,
    CONSTRAINT tag_definitions_authority_check CHECK ((authority = ANY (ARRAY['official'::text, 'user'::text]))),
    CONSTRAINT tag_definitions_edition_check CHECK ((edition = ANY (ARRAY['Java'::text, 'Bedrock'::text]))),
    CONSTRAINT tag_definitions_moderation_status_check CHECK ((moderation_status = ANY (ARRAY['pending'::text, 'approved'::text, 'rejected'::text, 'archived'::text]))),
    CONSTRAINT tag_definitions_non_numeric_unit_check CHECK (((value_type = 'numeric'::text) OR ((canonical_unit_key IS NULL) AND (default_display_unit_key IS NULL) AND (numeric_step IS NULL)))),
    CONSTRAINT tag_definitions_numeric_step_check CHECK (((numeric_step IS NULL) OR (numeric_step > (0)::numeric))),
    CONSTRAINT tag_definitions_query_name_format_check CHECK (((query_name IS NULL) OR (query_name ~ '^[a-z][a-z0-9_]{0,63}$'::text))),
    CONSTRAINT tag_definitions_record_operator_check CHECK (((record_operator IS NULL) OR (record_operator = ANY (ARRAY['present'::text, 'exact'::text, 'at_most'::text, 'at_least'::text])))),
    CONSTRAINT tag_definitions_record_operator_value_check CHECK ((((record_operator = 'present'::text) AND (value_type = 'none'::text)) OR ((record_operator = ANY (ARRAY['at_most'::text, 'at_least'::text])) AND (value_type = 'numeric'::text)) OR ((record_operator = 'exact'::text) AND (value_type <> 'none'::text)) OR (record_operator IS NULL))),
    CONSTRAINT tag_definitions_restriction_type_check CHECK ((((semantic_kind = 'restriction'::text) AND (restriction_type IS NOT NULL)) OR ((semantic_kind <> 'restriction'::text) AND (restriction_type IS NULL)))),
    CONSTRAINT tag_definitions_revision_positive CHECK ((revision > 0)),
    CONSTRAINT tag_definitions_semantic_kind_check CHECK ((semantic_kind = ANY (ARRAY['restriction'::text, 'pattern'::text, 'showcase'::text]))),
    CONSTRAINT tag_definitions_title_rank_check CHECK ((title_rank >= 0)),
    CONSTRAINT tag_definitions_user_kind_check CHECK (((authority = 'official'::text) OR ((record_operator IS NULL) AND ((semantic_kind = 'showcase'::text) OR ((semantic_kind = 'restriction'::text) AND (restriction_type = 'component'::text) AND (value_type = 'none'::text)))))),
    CONSTRAINT tag_definitions_value_type_check CHECK ((value_type = ANY (ARRAY['none'::text, 'numeric'::text, 'text'::text, 'boolean'::text])))
);

COMMENT ON TABLE public.tag_definitions IS 'A canonical tag that may be assigned to builds.';

COMMENT ON COLUMN public.tag_definitions.opposite_names IS 'Names for the absence of this tag, with the preferred title wording first.';

ALTER TABLE public.tag_definitions ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.tag_definitions_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.tag_record_thresholds (
    tag_id bigint NOT NULL,
    value_type text NOT NULL,
    numeric_value numeric NOT NULL,
    display_order integer NOT NULL,
    CONSTRAINT tag_record_thresholds_numeric_check CHECK ((value_type = 'numeric'::text))
);

COMMENT ON TABLE public.tag_record_thresholds IS 'A staff-seeded eager threshold for a parameterized restriction.';

CREATE TABLE public.tag_relations (
    source_tag_id bigint NOT NULL,
    relation_kind text NOT NULL,
    target_tag_id bigint NOT NULL,
    CONSTRAINT tag_relations_distinct_check CHECK ((source_tag_id <> target_tag_id)),
    CONSTRAINT tag_relations_kind_check CHECK ((relation_kind = ANY (ARRAY['implies'::text, 'incompatible'::text, 'is_a'::text])))
);

COMMENT ON TABLE public.tag_relations IS 'A semantic relationship between official restrictions.';

CREATE TABLE public.tag_review_actions (
    id bigint NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    reviewer_id integer,
    kind text NOT NULL,
    name text NOT NULL,
    action text NOT NULL,
    target text,
    mapped bigint[] NOT NULL,
    failed bigint[] NOT NULL,
    tag_id bigint
);

COMMENT ON TABLE public.tag_review_actions IS 'One staff decision about a tag or an unmatched tag name, and the builds it changed.';

COMMENT ON COLUMN public.tag_review_actions.tag_id IS 'The proposal or tag decided on, or None for a name no one had proposed.';

ALTER TABLE public.tag_review_actions ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.tag_review_actions_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.tag_slugs (
    slug text NOT NULL,
    tag_id bigint,
    CONSTRAINT tag_slugs_format_check CHECK ((slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'::text))
);

COMMENT ON TABLE public.tag_slugs IS 'Reserved tag URL spellings, retained after retirement.';

CREATE TABLE public.tag_translations (
    tag_id bigint NOT NULL,
    locale text NOT NULL,
    label text NOT NULL
);

COMMENT ON TABLE public.tag_translations IS 'A tag''s display name in one application locale.';

CREATE TABLE public.tag_units (
    key text NOT NULL,
    dimension text NOT NULL,
    symbol text NOT NULL,
    aliases text[] NOT NULL,
    scale_to_base numeric NOT NULL
);

COMMENT ON TABLE public.tag_units IS 'A unit accepted by numeric tag inputs.';

CREATE TABLE public.title_definition_tags (
    definition_id bigint NOT NULL,
    tag_role text NOT NULL,
    tag_id bigint NOT NULL,
    display_order smallint DEFAULT 0 NOT NULL,
    CONSTRAINT title_definition_tags_kind_check CHECK ((tag_role = 'restriction'::text))
);

COMMENT ON TABLE public.title_definition_tags IS 'A tag required by a record definition.';

CREATE TABLE public.title_definitions (
    id bigint NOT NULL,
    rules_revision_id bigint NOT NULL,
    materialization_source text DEFAULT 'eager'::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    title text NOT NULL,
    subtitle text,
    title_diagnostics jsonb DEFAULT '[]'::jsonb NOT NULL,
    title_id bigint NOT NULL,
    inline_name text NOT NULL,
    title_parts jsonb,
    CONSTRAINT title_definitions_materialization_source_check CHECK ((materialization_source = ANY (ARRAY['eager'::text, 'seeded'::text, 'public_lookup'::text])))
);

COMMENT ON TABLE public.title_definitions IS 'The wording of one stable record title under a rules revision.';

ALTER TABLE public.title_definitions ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.title_definitions_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.utilities (
    build_id bigint NOT NULL
);

COMMENT ON TABLE public.utilities IS 'A utility build.';

CREATE TABLE public.verification_attempts (
    provider text NOT NULL,
    subject text NOT NULL,
    consecutive_failures integer DEFAULT 0 NOT NULL,
    locked_until timestamp with time zone,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT verification_attempts_failures_non_negative CHECK ((consecutive_failures >= 0)),
    CONSTRAINT verification_attempts_provider_valid CHECK ((provider = ANY (ARRAY['discord'::text, 'java'::text, 'bedrock'::text])))
);

COMMENT ON TABLE public.verification_attempts IS 'Consecutive failed code redemptions for an external identity. A successful redemption resets the count.';

CREATE TABLE public.verification_codes (
    id bigint NOT NULL,
    minecraft_uuid uuid NOT NULL,
    code text NOT NULL,
    created timestamp with time zone DEFAULT now() NOT NULL,
    expires timestamp with time zone DEFAULT (now() + '00:10:00'::interval) NOT NULL,
    username text NOT NULL,
    valid boolean DEFAULT true NOT NULL,
    reserved_token text,
    reserved_until timestamp with time zone,
    CONSTRAINT verification_codes_reservation_complete CHECK (((reserved_token IS NULL) = (reserved_until IS NULL)))
);

COMMENT ON TABLE public.verification_codes IS 'A verification code for linking Java Edition identities.';

COMMENT ON COLUMN public.verification_codes.reserved_token IS 'Digest of the token holding this code while its consent prompt is open.';

COMMENT ON COLUMN public.verification_codes.reserved_until IS 'When the reservation expires and the code becomes available again.';

CREATE SEQUENCE public.verification_codes_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.verification_codes_id_seq OWNED BY public.verification_codes.id;

CREATE TABLE public.versions (
    id smallint NOT NULL,
    edition text NOT NULL,
    data_version integer,
    released_at timestamp with time zone,
    breaks_compatibility boolean DEFAULT false NOT NULL,
    label text NOT NULL,
    release_kind text DEFAULT 'release'::text NOT NULL,
    sort_order integer NOT NULL,
    CONSTRAINT versions_edition_check CHECK ((edition = ANY (ARRAY['Java'::text, 'Bedrock'::text]))),
    CONSTRAINT versions_kind_check CHECK ((((release_kind = 'release'::text) AND (label ~ '^[0-9]+[.][0-9]+[.][0-9]+$'::text)) OR ((release_kind = 'beta'::text) AND (edition = 'Java'::text) AND (label ~ '^Beta [0-9]+[.][0-9]+([.][0-9]+)?(_[0-9]+)?$'::text))))
);

COMMENT ON TABLE public.versions IS 'A version of Minecraft that a build is compatible with.';

COMMENT ON COLUMN public.versions.data_version IS 'Minecraft''s world-format number, used when retargeting schematics.

None means no data version is recorded. Bedrock and early Java releases do not
have one.';

CREATE SEQUENCE public.versions_id_seq
    AS smallint
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.versions_id_seq OWNED BY public.versions.id;

CREATE TABLE public.vote_ballot_events (
    id bigint NOT NULL,
    vote_session_id bigint NOT NULL,
    account_id integer,
    change text NOT NULL,
    option_identifier text,
    weight double precision,
    guild_id bigint,
    emoji text,
    recorded_at timestamp with time zone DEFAULT now() NOT NULL,
    discord_user_id bigint,
    CONSTRAINT vote_ballot_events_change_check CHECK ((change = ANY (ARRAY['cast'::text, 'clear'::text, 'void'::text]))),
    CONSTRAINT vote_ballot_events_one_voter_check CHECK ((num_nonnulls(account_id, discord_user_id) = 1)),
    CONSTRAINT vote_ballot_events_selection_check CHECK (((change = 'cast'::text) = ((option_identifier IS NOT NULL) AND (weight IS NOT NULL))))
);

COMMENT ON TABLE public.vote_ballot_events IS 'One change to an account''s ballot, kept after the ballot itself changes again.';

COMMENT ON COLUMN public.vote_ballot_events.option_identifier IS 'The option the ballot selects after a cast, or None after a clear or void.';

COMMENT ON COLUMN public.vote_ballot_events.guild_id IS 'The guild whose card the change came from, or None for a change made without Discord.';

COMMENT ON COLUMN public.vote_ballot_events.discord_user_id IS 'The voter''s Discord user ID when the change came from someone without a consented account.';

ALTER TABLE public.vote_ballot_events ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.vote_ballot_events_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.vote_session_option_aliases (
    id bigint NOT NULL,
    vote_session_id bigint NOT NULL,
    option_identifier text NOT NULL,
    guild_id bigint,
    emoji text NOT NULL,
    "position" smallint NOT NULL,
    CONSTRAINT vote_session_option_aliases_position_check CHECK (("position" >= 0))
);

COMMENT ON TABLE public.vote_session_option_aliases IS 'An emoji that selects a session option on one guild''s cards, or every guild''s when guild_id is None.';

ALTER TABLE public.vote_session_option_aliases ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.vote_session_option_aliases_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.vote_session_options (
    vote_session_id bigint NOT NULL,
    choice text NOT NULL,
    multiplier double precision DEFAULT 1.0 NOT NULL,
    "position" smallint NOT NULL,
    identifier text NOT NULL,
    label text,
    CONSTRAINT vote_session_options_choice_check CHECK ((choice = ANY (ARRAY['approve'::text, 'deny'::text, 'generic'::text]))),
    CONSTRAINT vote_session_options_multiplier_check CHECK (((multiplier > (0)::double precision) AND (multiplier <> 'Infinity'::double precision) AND (multiplier <> 'NaN'::double precision))),
    CONSTRAINT vote_session_options_position_check CHECK (("position" >= 0))
);

COMMENT ON TABLE public.vote_session_options IS 'Ordered options and positive weight multipliers captured for each vote session.';

CREATE TABLE public.vote_sessions (
    id bigint NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    status text NOT NULL,
    kind text NOT NULL,
    fail_threshold smallint,
    pass_threshold smallint,
    result text DEFAULT 'pending'::text NOT NULL,
    author_account_id integer NOT NULL,
    decided_by_staff boolean DEFAULT false NOT NULL,
    quorum smallint,
    staff_review_at timestamp with time zone,
    closed_at timestamp with time zone,
    CONSTRAINT vote_sessions_kind_check CHECK ((kind = ANY (ARRAY['build'::text, 'build_edit'::text, 'delete_log'::text, 'generic'::text]))),
    CONSTRAINT vote_sessions_result_check CHECK ((result = ANY (ARRAY['approved'::text, 'denied'::text, 'cancelled'::text, 'pending'::text]))),
    CONSTRAINT vote_sessions_status_check CHECK ((status = ANY (ARRAY['open'::text, 'closed'::text, 'counting'::text, 'review'::text, 'void'::text]))),
    CONSTRAINT vote_sessions_threshold_kind_check CHECK (
CASE
    WHEN (kind = 'generic'::text) THEN ((pass_threshold IS NULL) AND (fail_threshold IS NULL) AND (quorum IS NULL))
    ELSE ((pass_threshold IS NOT NULL) AND (fail_threshold IS NOT NULL) AND (quorum IS NOT NULL) AND (pass_threshold > 0) AND (fail_threshold < 0) AND (quorum > 0))
END)
);

COMMENT ON TABLE public.vote_sessions IS 'A voting session for builds, log deletions, or generic polls.';

COMMENT ON COLUMN public.vote_sessions.fail_threshold IS 'Negative net score required for denial, or None for a generic poll.';

COMMENT ON COLUMN public.vote_sessions.pass_threshold IS 'Positive net score required for approval, or None for a generic poll.';

COMMENT ON COLUMN public.vote_sessions.result IS 'Pending until closure; threshold outcomes are approved or denied, and other closures are cancelled.';

COMMENT ON COLUMN public.vote_sessions.decided_by_staff IS 'Whether staff closed the session with their own result rather than its tally deciding.';

COMMENT ON COLUMN public.vote_sessions.quorum IS 'Ballots required before either threshold decides, or None for a generic poll.';

COMMENT ON COLUMN public.vote_sessions.staff_review_at IS 'When a build review still open goes to staff to decide; None for other kinds.';

ALTER TABLE public.vote_sessions ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.vote_sessions_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.votes (
    vote_session_id bigint NOT NULL,
    weight double precision NOT NULL,
    guild_id bigint,
    account_id integer,
    option_identifier text NOT NULL,
    emoji text,
    id bigint NOT NULL,
    discord_user_id bigint,
    CONSTRAINT votes_one_voter_check CHECK ((num_nonnulls(account_id, discord_user_id) = 1)),
    CONSTRAINT votes_weight_check CHECK (((weight > (0)::double precision) AND (weight <> 'Infinity'::double precision) AND (weight <> 'NaN'::double precision)))
);

COMMENT ON TABLE public.votes IS 'One voter''s selected option and the positive weight it was cast with.';

COMMENT ON COLUMN public.votes.weight IS 'Positive magnitude fixed at cast; the option''s choice determines the sign used in threshold scoring.';

COMMENT ON COLUMN public.votes.guild_id IS 'The guild whose card the ballot was cast on, or None for a ballot cast without Discord.';

COMMENT ON COLUMN public.votes.emoji IS 'The alias the ballot was cast with, which a public card keeps as the voter''s reaction.';

COMMENT ON COLUMN public.votes.discord_user_id IS 'The voter''s Discord user ID when they voted through the bot without a consented account.';

ALTER TABLE public.votes ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.votes_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE public.web_sessions (
    id uuid NOT NULL,
    token_hash bytea NOT NULL,
    account_id integer NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    last_seen_at timestamp with time zone DEFAULT now() NOT NULL,
    revoked_at timestamp with time zone,
    user_agent text
);

COMMENT ON TABLE public.web_sessions IS 'A revocable opaque browser session.';

ALTER TABLE public.work_activity ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.work_activity_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

ALTER TABLE ONLY public.accounts ALTER COLUMN id SET DEFAULT nextval('public.accounts_id_seq'::regclass);

ALTER TABLE ONLY public.build_schematics ALTER COLUMN id SET DEFAULT nextval('public.build_schematics_id_seq'::regclass);

ALTER TABLE ONLY public.builds ALTER COLUMN id SET DEFAULT nextval('public.submissions_submission_id_seq'::regclass);

ALTER TABLE ONLY public.catalogue_reports ALTER COLUMN id SET DEFAULT nextval('public.catalogue_reports_id_seq'::regclass);

ALTER TABLE ONLY public.creator_alias_claims ALTER COLUMN id SET DEFAULT nextval('public.creator_alias_claims_id_seq'::regclass);

ALTER TABLE ONLY public.creator_aliases ALTER COLUMN id SET DEFAULT nextval('public.creator_aliases_id_seq'::regclass);

ALTER TABLE ONLY public.runtime_setting_changes ALTER COLUMN id SET DEFAULT nextval('public.runtime_setting_changes_id_seq'::regclass);

ALTER TABLE ONLY public.schematic_jobs ALTER COLUMN id SET DEFAULT nextval('public.schematic_jobs_id_seq'::regclass);

ALTER TABLE ONLY public.schematic_renders ALTER COLUMN id SET DEFAULT nextval('public.schematic_renders_id_seq'::regclass);

ALTER TABLE ONLY public.verification_codes ALTER COLUMN id SET DEFAULT nextval('public.verification_codes_id_seq'::regclass);

ALTER TABLE ONLY public.versions ALTER COLUMN id SET DEFAULT nextval('public.versions_id_seq'::regclass);

ALTER TABLE ONLY public.account_identities
    ADD CONSTRAINT account_identities_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.account_identities
    ADD CONSTRAINT account_identities_provider_subject_key UNIQUE (provider, subject);

ALTER TABLE ONLY public.account_merge_tickets
    ADD CONSTRAINT account_merge_tickets_pkey PRIMARY KEY (account_id);

ALTER TABLE ONLY public.account_profiles
    ADD CONSTRAINT account_profiles_pkey PRIMARY KEY (account_id);

ALTER TABLE ONLY public.accounts
    ADD CONSTRAINT accounts_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.accounts
    ADD CONSTRAINT accounts_public_account_id_key UNIQUE (public_account_id);

ALTER TABLE ONLY public.api_keys
    ADD CONSTRAINT api_keys_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.build_compatible_versions
    ADD CONSTRAINT build_compatible_versions_pkey PRIMARY KEY (build_id, version_id);

ALTER TABLE ONLY public.build_credits
    ADD CONSTRAINT build_credits_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.build_credits
    ADD CONSTRAINT build_credits_position_key UNIQUE (build_id, "position") DEFERRABLE INITIALLY DEFERRED;

ALTER TABLE ONLY public.build_edit_history
    ADD CONSTRAINT build_edit_history_build_id_key UNIQUE (build_id, operation_id);

ALTER TABLE ONLY public.build_edit_history
    ADD CONSTRAINT build_edit_history_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.build_edit_pending
    ADD CONSTRAINT build_edit_pending_pkey PRIMARY KEY (transaction_id, build_id);

ALTER TABLE ONLY public.build_favourites
    ADD CONSTRAINT build_favourites_pkey PRIMARY KEY (account_id, build_id);

ALTER TABLE ONLY public.build_history_states
    ADD CONSTRAINT build_history_states_build_id_key UNIQUE (build_id, id);

ALTER TABLE ONLY public.build_history_states
    ADD CONSTRAINT build_history_states_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.build_image_mirrors
    ADD CONSTRAINT build_image_mirrors_build_id_url_key UNIQUE (build_id, url);

ALTER TABLE ONLY public.build_image_mirrors
    ADD CONSTRAINT build_image_mirrors_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.build_lineage_confirmations
    ADD CONSTRAINT build_lineage_confirmations_pkey PRIMARY KEY (build_id);

ALTER TABLE ONLY public.build_links
    ADD CONSTRAINT build_links_pkey PRIMARY KEY (build_id, url);

ALTER TABLE ONLY public.build_schematics
    ADD CONSTRAINT build_schematics_build_file_key UNIQUE (build_id, file_sha256);

ALTER TABLE ONLY public.build_schematics
    ADD CONSTRAINT build_schematics_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.build_source_messages
    ADD CONSTRAINT build_source_messages_pkey PRIMARY KEY (build_id, message_id);

ALTER TABLE ONLY public.build_submissions
    ADD CONSTRAINT build_submissions_edit_vote_id_key UNIQUE (edit_vote_id);

ALTER TABLE ONLY public.build_submissions
    ADD CONSTRAINT build_submissions_finalization_job_id_key UNIQUE (finalization_job_id);

ALTER TABLE ONLY public.build_submissions
    ADD CONSTRAINT build_submissions_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.build_tag_assignments
    ADD CONSTRAINT build_tag_assignments_pkey PRIMARY KEY (build_id, tag_id);

ALTER TABLE ONLY public.build_version_reports
    ADD CONSTRAINT build_version_reports_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.build_versions
    ADD CONSTRAINT build_versions_pkey PRIMARY KEY (build_id, version_id);

ALTER TABLE ONLY public.build_vote_sessions
    ADD CONSTRAINT build_vote_sessions_pkey PRIMARY KEY (vote_session_id);

ALTER TABLE ONLY public.builds
    ADD CONSTRAINT builds_source_submission_draft_id_key UNIQUE (source_submission_draft_id);

ALTER TABLE ONLY public.case_staff_role_holders
    ADD CONSTRAINT case_staff_role_holders_pkey PRIMARY KEY (role_id, discord_user_id);

ALTER TABLE ONLY public.catalogue_preferences
    ADD CONSTRAINT catalogue_preferences_pkey PRIMARY KEY (account_id, scope);

ALTER TABLE ONLY public.catalogue_reports
    ADD CONSTRAINT catalogue_reports_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.cli_device_enrollments
    ADD CONSTRAINT cli_device_enrollments_device_code_hash_key UNIQUE (device_code_hash);

ALTER TABLE ONLY public.cli_device_enrollments
    ADD CONSTRAINT cli_device_enrollments_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.cli_device_enrollments
    ADD CONSTRAINT cli_device_enrollments_user_code_hash_key UNIQUE (user_code_hash);

ALTER TABLE ONLY public.cli_devices
    ADD CONSTRAINT cli_devices_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.cli_devices
    ADD CONSTRAINT cli_devices_public_key_key UNIQUE (public_key);

ALTER TABLE ONLY public.cli_session_challenges
    ADD CONSTRAINT cli_session_challenges_nonce_hash_key UNIQUE (nonce_hash);

ALTER TABLE ONLY public.cli_session_challenges
    ADD CONSTRAINT cli_session_challenges_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.cli_sessions
    ADD CONSTRAINT cli_sessions_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.cli_sessions
    ADD CONSTRAINT cli_sessions_token_hash_key UNIQUE (token_hash);

ALTER TABLE ONLY public.collection_entries
    ADD CONSTRAINT collection_entries_order UNIQUE (collection_id, "position") DEFERRABLE INITIALLY DEFERRED;

ALTER TABLE ONLY public.collection_entries
    ADD CONSTRAINT collection_entries_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.collections
    ADD CONSTRAINT collections_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.conversation_deliveries
    ADD CONSTRAINT conversation_deliveries_message_id_key UNIQUE (message_id);

ALTER TABLE ONLY public.conversation_deliveries
    ADD CONSTRAINT conversation_deliveries_pkey PRIMARY KEY (entry_id);

ALTER TABLE ONLY public.conversation_entries
    ADD CONSTRAINT conversation_entries_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.conversation_threads
    ADD CONSTRAINT conversation_threads_pkey PRIMARY KEY (conversation_id);

ALTER TABLE ONLY public.conversation_threads
    ADD CONSTRAINT conversation_threads_thread_id_key UNIQUE (thread_id);

ALTER TABLE ONLY public.conversations
    ADD CONSTRAINT conversations_edit_submission_id_key UNIQUE (edit_submission_id);

ALTER TABLE ONLY public.conversations
    ADD CONSTRAINT conversations_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.creator_alias_claims
    ADD CONSTRAINT creator_alias_claims_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.creator_aliases
    ADD CONSTRAINT creator_aliases_normalized_name_key UNIQUE (normalized_name);

ALTER TABLE ONLY public.creator_aliases
    ADD CONSTRAINT creator_aliases_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.delete_log_vote_sessions
    ADD CONSTRAINT delete_log_vote_sessions_pkey PRIMARY KEY (vote_session_id);

ALTER TABLE ONLY public.discord_locale_preferences
    ADD CONSTRAINT discord_locale_preferences_pkey PRIMARY KEY (discord_id);

ALTER TABLE ONLY public.discord_post_sends
    ADD CONSTRAINT discord_post_sends_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.discord_post_sends
    ADD CONSTRAINT discord_post_sends_resource_channel_key UNIQUE (resource_kind, resource_key, channel_id);

ALTER TABLE ONLY public.discord_posts
    ADD CONSTRAINT discord_posts_pkey PRIMARY KEY (message_id);

ALTER TABLE ONLY public.discord_sync_queue
    ADD CONSTRAINT discord_sync_queue_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.discord_sync_queue
    ADD CONSTRAINT discord_sync_queue_resource_key UNIQUE (resource_kind, source_key);

ALTER TABLE ONLY public.discord_title_preferences
    ADD CONSTRAINT discord_title_preferences_pkey PRIMARY KEY (discord_id);

ALTER TABLE ONLY public.domain_event_consumers
    ADD CONSTRAINT domain_event_consumers_pkey PRIMARY KEY (name);

ALTER TABLE ONLY public.domain_event_deliveries
    ADD CONSTRAINT domain_event_deliveries_pkey PRIMARY KEY (event_id, consumer);

ALTER TABLE ONLY public.domain_events
    ADD CONSTRAINT domain_events_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.door_range_recompute_queue
    ADD CONSTRAINT door_range_recompute_queue_pkey PRIMARY KEY (query_id);

ALTER TABLE ONLY public.door_range_registrations
    ADD CONSTRAINT door_range_registrations_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.door_range_registrations
    ADD CONSTRAINT door_range_registrations_query_key_key UNIQUE (query_key);

ALTER TABLE ONLY public.door_range_runs
    ADD CONSTRAINT door_range_runs_generation_key UNIQUE (query_id, generation);

ALTER TABLE ONLY public.door_range_runs
    ADD CONSTRAINT door_range_runs_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.door_range_snapshots
    ADD CONSTRAINT door_range_snapshots_pkey PRIMARY KEY (run_id);

ALTER TABLE ONLY public.door_region_attempts
    ADD CONSTRAINT door_region_attempts_pkey PRIMARY KEY (query_id, run_id);

ALTER TABLE ONLY public.door_region_queries
    ADD CONSTRAINT door_region_queries_identity_key_key UNIQUE (identity_key);

ALTER TABLE ONLY public.door_region_queries
    ADD CONSTRAINT door_region_queries_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.door_region_snapshots
    ADD CONSTRAINT door_region_snapshots_pkey PRIMARY KEY (digest);

ALTER TABLE ONLY public.door_span_holders
    ADD CONSTRAINT door_span_holders_pkey PRIMARY KEY (record_id, build_id);

ALTER TABLE ONLY public.door_span_records
    ADD CONSTRAINT door_span_records_identity_key UNIQUE NULLS NOT DISTINCT (query_id, shape, size, depth);

ALTER TABLE ONLY public.door_span_records
    ADD CONSTRAINT door_span_records_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.doors
    ADD CONSTRAINT doors_pkey PRIMARY KEY (build_id);

ALTER TABLE ONLY public.edit_operations
    ADD CONSTRAINT edit_operations_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.entrances
    ADD CONSTRAINT entrances_pkey PRIMARY KEY (build_id);

ALTER TABLE ONLY public.error_reports
    ADD CONSTRAINT error_reports_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.extenders
    ADD CONSTRAINT extenders_pkey PRIMARY KEY (build_id);

ALTER TABLE ONLY public.generic_vote_role_weights
    ADD CONSTRAINT generic_vote_role_weights_pkey PRIMARY KEY (vote_session_id, role_id);

ALTER TABLE ONLY public.generic_vote_sessions
    ADD CONSTRAINT generic_vote_sessions_pkey PRIMARY KEY (vote_session_id);

ALTER TABLE ONLY public.guild_vote_emojis
    ADD CONSTRAINT guild_vote_emojis_pkey PRIMARY KEY (guild_id, kind, emoji);

ALTER TABLE ONLY public.guild_vote_emojis
    ADD CONSTRAINT guild_vote_emojis_position_key UNIQUE (guild_id, kind, "position");

ALTER TABLE ONLY public.guild_vote_role_weights
    ADD CONSTRAINT guild_vote_role_weights_pkey PRIMARY KEY (guild_id, kind, role_id);

ALTER TABLE ONLY public.idempotency_requests
    ADD CONSTRAINT idempotency_requests_caller_key UNIQUE (caller, idempotency_key);

ALTER TABLE ONLY public.idempotency_requests
    ADD CONSTRAINT idempotency_requests_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.image_mirror_host_cooldowns
    ADD CONSTRAINT image_mirror_host_cooldowns_pkey PRIMARY KEY (host);

ALTER TABLE ONLY public.impersonated_edits
    ADD CONSTRAINT impersonated_edits_pkey PRIMARY KEY (operation_id);

ALTER TABLE ONLY public.impersonation_sessions
    ADD CONSTRAINT impersonation_sessions_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.impersonation_uses
    ADD CONSTRAINT impersonation_uses_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.media_artifact_objects
    ADD CONSTRAINT media_artifact_objects_pkey PRIMARY KEY (object_key);

ALTER TABLE ONLY public.media_artifact_publications
    ADD CONSTRAINT media_artifact_publications_pkey PRIMARY KEY (object_key, upload_id, claim_token);

ALTER TABLE ONLY public.media_artifacts
    ADD CONSTRAINT media_artifacts_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.media_artifacts
    ADD CONSTRAINT media_artifacts_upload_role_key UNIQUE (upload_id, role);

ALTER TABLE ONLY public.media_draft_references
    ADD CONSTRAINT media_draft_references_pkey PRIMARY KEY (draft_id, upload_id);

ALTER TABLE ONLY public.media_normalization_jobs
    ADD CONSTRAINT media_normalization_jobs_pkey PRIMARY KEY (upload_id);

ALTER TABLE ONLY public.media_uploads
    ADD CONSTRAINT media_uploads_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.media_uploads
    ADD CONSTRAINT media_uploads_source_object_key_key UNIQUE (source_object_key);

ALTER TABLE ONLY public.messages
    ADD CONSTRAINT messages_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.minecraft_paper_installations
    ADD CONSTRAINT minecraft_paper_installations_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.minecraft_player_challenges
    ADD CONSTRAINT minecraft_player_challenges_device_code_hash_key UNIQUE (device_code_hash);

ALTER TABLE ONLY public.minecraft_player_challenges
    ADD CONSTRAINT minecraft_player_challenges_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.minecraft_player_challenges
    ADD CONSTRAINT minecraft_player_challenges_user_code_hash_key UNIQUE (user_code_hash);

ALTER TABLE ONLY public.minecraft_player_grants
    ADD CONSTRAINT minecraft_player_grants_challenge_id_key UNIQUE (challenge_id);

ALTER TABLE ONLY public.minecraft_player_grants
    ADD CONSTRAINT minecraft_player_grants_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.minecraft_player_grants
    ADD CONSTRAINT minecraft_player_grants_token_hash_key UNIQUE (token_hash);

ALTER TABLE ONLY public.notification_deliveries
    ADD CONSTRAINT notification_deliveries_notification_id_key UNIQUE (notification_id);

ALTER TABLE ONLY public.notification_deliveries
    ADD CONSTRAINT notification_deliveries_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.notification_profiles
    ADD CONSTRAINT notification_profiles_pkey PRIMARY KEY (account_id);

ALTER TABLE ONLY public.notification_subscriptions
    ADD CONSTRAINT notification_subscriptions_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.notifications
    ADD CONSTRAINT notifications_id_account_key UNIQUE (id, account_id);

ALTER TABLE ONLY public.notifications
    ADD CONSTRAINT notifications_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.notifications
    ADD CONSTRAINT notifications_source_key_key UNIQUE (source_key);

ALTER TABLE ONLY public.oauth_states
    ADD CONSTRAINT oauth_states_pkey PRIMARY KEY (state);

ALTER TABLE ONLY public.official_tag_syncs
    ADD CONSTRAINT official_tag_syncs_pkey PRIMARY KEY (revision);

ALTER TABLE ONLY public.other_builds
    ADD CONSTRAINT other_builds_pkey PRIMARY KEY (build_id);

ALTER TABLE ONLY public.permission_audit_log
    ADD CONSTRAINT permission_audit_log_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.permission_epoch
    ADD CONSTRAINT permission_epoch_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.permission_grants
    ADD CONSTRAINT permission_grants_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.permission_role_assignments
    ADD CONSTRAINT permission_role_assignments_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.permission_role_includes
    ADD CONSTRAINT permission_role_includes_pkey PRIMARY KEY (role_id, included_role_id);

ALTER TABLE ONLY public.permission_role_patterns
    ADD CONSTRAINT permission_role_patterns_pkey PRIMARY KEY (role_id, pattern);

ALTER TABLE ONLY public.permission_roles
    ADD CONSTRAINT permission_roles_builtin_key_key UNIQUE (builtin_key);

ALTER TABLE ONLY public.permission_roles
    ADD CONSTRAINT permission_roles_guild_slug_key UNIQUE NULLS NOT DISTINCT (guild_id, slug);

ALTER TABLE ONLY public.permission_roles
    ADD CONSTRAINT permission_roles_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.profile_clear_audit
    ADD CONSTRAINT profile_clear_audit_pkey PRIMARY KEY (operation_id);

ALTER TABLE ONLY public.public_account_redirects
    ADD CONSTRAINT public_account_redirects_pkey PRIMARY KEY (retired_public_account_id);

ALTER TABLE ONLY public.record_categories
    ADD CONSTRAINT record_categories_identity UNIQUE NULLS NOT DISTINCT (build_kind, edition, door_size, extender_length, orientation, type_ids, type_names, restriction_ids, restriction_values);

ALTER TABLE ONLY public.record_categories
    ADD CONSTRAINT record_categories_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.record_category_memberships
    ADD CONSTRAINT record_category_memberships_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.record_category_memberships
    ADD CONSTRAINT record_category_memberships_scope_key UNIQUE NULLS NOT DISTINCT (version_id, category_id);

ALTER TABLE ONLY public.record_computation_runs
    ADD CONSTRAINT record_computation_runs_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.record_drift
    ADD CONSTRAINT record_drift_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.record_headlines
    ADD CONSTRAINT record_headlines_pkey PRIMARY KEY (build_id, title_id);

ALTER TABLE ONLY public.record_input_generations
    ADD CONSTRAINT record_input_generations_pkey PRIMARY KEY (build_kind);

ALTER TABLE ONLY public.record_listing_revisions
    ADD CONSTRAINT record_listing_revisions_pkey PRIMARY KEY (source);

ALTER TABLE ONLY public.record_recompute_queue
    ADD CONSTRAINT record_recompute_queue_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.record_recompute_queue
    ADD CONSTRAINT record_recompute_queue_scope_key_key UNIQUE (scope_key);

ALTER TABLE ONLY public.record_timeline_current
    ADD CONSTRAINT record_timeline_current_no_overlap EXCLUDE USING gist (title_id WITH =, releases WITH &&);

ALTER TABLE ONLY public.record_timeline_current
    ADD CONSTRAINT record_timeline_current_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.record_timeline_outcome_builds
    ADD CONSTRAINT record_timeline_outcome_builds_pkey PRIMARY KEY (outcome_id, build_id);

ALTER TABLE ONLY public.record_timeline_outcomes
    ADD CONSTRAINT record_timeline_outcomes_digest_key UNIQUE (digest);

ALTER TABLE ONLY public.record_timeline_outcomes
    ADD CONSTRAINT record_timeline_outcomes_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.record_timeline_periods
    ADD CONSTRAINT record_timeline_periods_all_time_no_overlap EXCLUDE USING gist (title_id WITH =, held_during WITH &&) WHERE ((releases IS NULL));

ALTER TABLE ONLY public.record_timeline_periods
    ADD CONSTRAINT record_timeline_periods_no_overlap EXCLUDE USING gist (title_id WITH =, releases WITH &&, held_during WITH &&);

ALTER TABLE ONLY public.record_timeline_periods
    ADD CONSTRAINT record_timeline_periods_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.record_timeline_publications
    ADD CONSTRAINT record_timeline_publications_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.record_timeline_published_outcomes
    ADD CONSTRAINT record_timeline_published_outcomes_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.record_timeline_titles
    ADD CONSTRAINT record_timeline_titles_identity UNIQUE (category_id, base_title);

ALTER TABLE ONLY public.record_timeline_titles
    ADD CONSTRAINT record_timeline_titles_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.record_version_aliases
    ADD CONSTRAINT record_version_aliases_pkey PRIMARY KEY (edition, name);

ALTER TABLE ONLY public.retained_media_previews
    ADD CONSTRAINT retained_media_previews_pkey PRIMARY KEY (artifact_id);

ALTER TABLE ONLY public.rules_revisions
    ADD CONSTRAINT rules_revisions_content_key UNIQUE (rules_source_digest, ranking_version, title_format_version);

ALTER TABLE ONLY public.rules_revisions
    ADD CONSTRAINT rules_revisions_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.runtime_setting_changes
    ADD CONSTRAINT runtime_setting_changes_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.runtime_settings
    ADD CONSTRAINT runtime_settings_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.saved_filters
    ADD CONSTRAINT saved_filters_name_key UNIQUE (account_id, listing, name);

ALTER TABLE ONLY public.saved_filters
    ADD CONSTRAINT saved_filters_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.schematic_files
    ADD CONSTRAINT schematic_files_pkey PRIMARY KEY (sha256);

ALTER TABLE ONLY public.schematic_jobs
    ADD CONSTRAINT schematic_jobs_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.schematic_preview_objects
    ADD CONSTRAINT schematic_preview_objects_pkey PRIMARY KEY (object_key);

ALTER TABLE ONLY public.schematic_render_queue
    ADD CONSTRAINT schematic_render_queue_pkey PRIMARY KEY (build_id);

ALTER TABLE ONLY public.schematic_renders
    ADD CONSTRAINT schematic_renders_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.schematic_renders
    ADD CONSTRAINT schematic_renders_schematic_recipe_key UNIQUE (build_schematic_id, recipe_hash);

ALTER TABLE ONLY public.search_documents
    ADD CONSTRAINT search_documents_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.search_documents
    ADD CONSTRAINT search_documents_resource_key UNIQUE (resource_kind, source_key);

ALTER TABLE ONLY public.search_embedding_queue
    ADD CONSTRAINT search_embedding_queue_pkey PRIMARY KEY (document_id);

ALTER TABLE ONLY public.search_projection_queue
    ADD CONSTRAINT search_projection_queue_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.search_projection_queue
    ADD CONSTRAINT search_projection_queue_resource_key UNIQUE (resource_kind, source_key);

ALTER TABLE ONLY public.search_terms
    ADD CONSTRAINT search_terms_pkey PRIMARY KEY (term);

ALTER TABLE ONLY public.search_values
    ADD CONSTRAINT search_values_pkey PRIMARY KEY (document_id, field_name, ordinal);

ALTER TABLE ONLY public.server_settings
    ADD CONSTRAINT server_settings_fastest_channel_id_key UNIQUE (fastest_channel_id);

ALTER TABLE ONLY public.server_settings
    ADD CONSTRAINT server_settings_first_channel_id_key UNIQUE (first_channel_id);

ALTER TABLE ONLY public.server_settings
    ADD CONSTRAINT server_settings_pkey PRIMARY KEY (server_id);

ALTER TABLE ONLY public.server_settings
    ADD CONSTRAINT server_settings_smallest_channel_id_key UNIQUE (smallest_channel_id);

ALTER TABLE ONLY public.starboard_emojis
    ADD CONSTRAINT starboard_emojis_pkey PRIMARY KEY (starboard_id, emoji);

ALTER TABLE ONLY public.starboard_entries
    ADD CONSTRAINT starboard_entries_pkey PRIMARY KEY (starboard_id, origin_message_id);

ALTER TABLE ONLY public.starboard_origin_messages
    ADD CONSTRAINT starboard_origin_messages_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.starboard_role_multipliers
    ADD CONSTRAINT starboard_role_multipliers_pkey PRIMARY KEY (starboard_id, role_id);

ALTER TABLE ONLY public.starboard_sources
    ADD CONSTRAINT starboard_sources_pkey PRIMARY KEY (starboard_id, guild_id, channel_id);

ALTER TABLE ONLY public.starboard_votes
    ADD CONSTRAINT starboard_votes_pkey PRIMARY KEY (starboard_id, origin_message_id, user_id);

ALTER TABLE ONLY public.starboards
    ADD CONSTRAINT starboards_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.submission_draft_changes
    ADD CONSTRAINT submission_draft_changes_draft_idempotency_key UNIQUE (draft_id, idempotency_key);

ALTER TABLE ONLY public.submission_draft_changes
    ADD CONSTRAINT submission_draft_changes_draft_revision_key UNIQUE (draft_id, resulting_revision);

ALTER TABLE ONLY public.submission_draft_changes
    ADD CONSTRAINT submission_draft_changes_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.submission_draft_editors
    ADD CONSTRAINT submission_draft_editors_pkey PRIMARY KEY (draft_id, account_id);

ALTER TABLE ONLY public.submission_draft_schematics
    ADD CONSTRAINT submission_draft_schematics_pkey PRIMARY KEY (draft_id, source_id);

ALTER TABLE ONLY public.submission_drafts
    ADD CONSTRAINT submission_drafts_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.submission_finalization_inputs
    ADD CONSTRAINT submission_finalization_inputs_pkey PRIMARY KEY (job_id);

ALTER TABLE ONLY public.submission_finalization_jobs
    ADD CONSTRAINT submission_finalization_jobs_draft_attempt_key UNIQUE (draft_id, attempt_number);

ALTER TABLE ONLY public.submission_finalization_jobs
    ADD CONSTRAINT submission_finalization_jobs_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.submission_finalization_results
    ADD CONSTRAINT submission_finalization_results_pkey PRIMARY KEY (job_id);

ALTER TABLE ONLY public.submission_inference_runs
    ADD CONSTRAINT submission_inference_runs_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.submission_receipt_media
    ADD CONSTRAINT submission_receipt_media_pkey PRIMARY KEY (job_id, upload_id);

ALTER TABLE ONLY public.submission_revision_proposals
    ADD CONSTRAINT submission_revision_proposals_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.submission_schematic_sources
    ADD CONSTRAINT submission_schematic_sources_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.submission_supplied_attachments
    ADD CONSTRAINT submission_supplied_attachments_pkey PRIMARY KEY (draft_id, source_id);

ALTER TABLE ONLY public.builds
    ADD CONSTRAINT submissions_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.tag_aliases
    ADD CONSTRAINT tag_aliases_pkey PRIMARY KEY (tag_id, normalized_alias);

ALTER TABLE ONLY public.tag_applicabilities
    ADD CONSTRAINT tag_applicabilities_pkey PRIMARY KEY (tag_id, build_kind);

ALTER TABLE ONLY public.tag_definitions
    ADD CONSTRAINT tag_definitions_id_value_type_key UNIQUE (id, value_type);

ALTER TABLE ONLY public.tag_definitions
    ADD CONSTRAINT tag_definitions_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.tag_definitions
    ADD CONSTRAINT tag_definitions_stable_key_key UNIQUE (stable_key);

ALTER TABLE ONLY public.tag_record_thresholds
    ADD CONSTRAINT tag_record_thresholds_pkey PRIMARY KEY (tag_id, numeric_value);

ALTER TABLE ONLY public.tag_relations
    ADD CONSTRAINT tag_relations_pkey PRIMARY KEY (source_tag_id, relation_kind, target_tag_id);

ALTER TABLE ONLY public.tag_review_actions
    ADD CONSTRAINT tag_review_actions_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.tag_slugs
    ADD CONSTRAINT tag_slugs_owner_key UNIQUE (slug, tag_id);

ALTER TABLE ONLY public.tag_slugs
    ADD CONSTRAINT tag_slugs_pkey PRIMARY KEY (slug);

ALTER TABLE ONLY public.tag_translations
    ADD CONSTRAINT tag_translations_pkey PRIMARY KEY (tag_id, locale);

ALTER TABLE ONLY public.tag_units
    ADD CONSTRAINT tag_units_pkey PRIMARY KEY (key);

ALTER TABLE ONLY public.title_definition_tags
    ADD CONSTRAINT title_definition_tags_pkey PRIMARY KEY (definition_id, tag_role, tag_id);

ALTER TABLE ONLY public.title_definitions
    ADD CONSTRAINT title_definitions_identity_key UNIQUE (rules_revision_id, title_id);

ALTER TABLE ONLY public.title_definitions
    ADD CONSTRAINT title_definitions_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.utilities
    ADD CONSTRAINT utilities_pkey PRIMARY KEY (build_id);

ALTER TABLE ONLY public.verification_attempts
    ADD CONSTRAINT verification_attempts_pkey PRIMARY KEY (provider, subject);

ALTER TABLE ONLY public.verification_codes
    ADD CONSTRAINT verification_codes_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.versions
    ADD CONSTRAINT versions_edition_id_key UNIQUE (edition, id);

ALTER TABLE ONLY public.versions
    ADD CONSTRAINT versions_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.versions
    ADD CONSTRAINT versions_sort_order_key UNIQUE (edition, sort_order);

ALTER TABLE ONLY public.vote_ballot_events
    ADD CONSTRAINT vote_ballot_events_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.vote_session_option_aliases
    ADD CONSTRAINT vote_session_option_aliases_emoji_key UNIQUE NULLS NOT DISTINCT (vote_session_id, guild_id, emoji);

ALTER TABLE ONLY public.vote_session_option_aliases
    ADD CONSTRAINT vote_session_option_aliases_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.vote_session_option_aliases
    ADD CONSTRAINT vote_session_option_aliases_position_key UNIQUE NULLS NOT DISTINCT (vote_session_id, guild_id, "position");

ALTER TABLE ONLY public.vote_session_options
    ADD CONSTRAINT vote_session_options_pkey PRIMARY KEY (vote_session_id, identifier);

ALTER TABLE ONLY public.vote_sessions
    ADD CONSTRAINT vote_sessions_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.votes
    ADD CONSTRAINT votes_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.web_sessions
    ADD CONSTRAINT web_sessions_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.web_sessions
    ADD CONSTRAINT web_sessions_token_hash_key UNIQUE (token_hash);

ALTER TABLE ONLY public.work_activity
    ADD CONSTRAINT work_activity_pkey PRIMARY KEY (id);

CREATE INDEX account_identities_account_provider_idx ON public.account_identities USING btree (account_id, provider);

CREATE INDEX account_merge_tickets_code_digest_idx ON public.account_merge_tickets USING btree (code_digest);

CREATE INDEX account_profiles_avatar_identity_idx ON public.account_profiles USING btree (avatar_identity_id);

CREATE INDEX api_keys_active ON public.api_keys USING btree (key_id) WHERE (revoked_at IS NULL);

CREATE INDEX api_keys_created_by_idx ON public.api_keys USING btree (created_by_account_id);

CREATE UNIQUE INDEX api_keys_key_id_key ON public.api_keys USING btree (key_id);

CREATE INDEX api_keys_owner_idx ON public.api_keys USING btree (owner_account_id);

CREATE INDEX build_compatible_versions_version_idx ON public.build_compatible_versions USING btree (version_id);

CREATE INDEX build_credits_alias_idx ON public.build_credits USING btree (alias_id);

CREATE INDEX build_credits_subject_idx ON public.build_credits USING btree (kind, subject);

CREATE INDEX build_edit_history_timeline_idx ON public.build_edit_history USING btree (build_id, id);

CREATE INDEX build_lineage_confirmations_account_idx ON public.build_lineage_confirmations USING btree (account_id);

CREATE INDEX build_schematics_block_count_idx ON public.build_schematics USING btree (block_count);

CREATE INDEX build_schematics_build_id_idx ON public.build_schematics USING btree (build_id);

CREATE INDEX build_schematics_file_sha256_idx ON public.build_schematics USING btree (file_sha256);

CREATE INDEX build_schematics_fingerprint_shape_idx ON public.build_schematics USING btree (fingerprint_shape, analyzer_version) WHERE (fingerprint_shape IS NOT NULL);

CREATE INDEX build_schematics_fingerprint_structural_idx ON public.build_schematics USING btree (fingerprint_structural, analyzer_version) WHERE (fingerprint_structural IS NOT NULL);

CREATE UNIQUE INDEX build_schematics_one_primary_per_build ON public.build_schematics USING btree (build_id) WHERE is_primary;

CREATE INDEX build_schematics_public_idx ON public.build_schematics USING btree (build_id, id) WHERE ((visibility = ANY (ARRAY['public_view'::text, 'public_download'::text])) AND (withdrawn_at IS NULL));

CREATE INDEX build_schematics_rights_attested_by_idx ON public.build_schematics USING btree (rights_attested_by_account_id);

CREATE INDEX build_schematics_uploaded_by_idx ON public.build_schematics USING btree (uploaded_by_account_id);

CREATE INDEX build_source_messages_message_id_idx ON public.build_source_messages USING btree (message_id);

CREATE INDEX build_submissions_build_idx ON public.build_submissions USING btree (build_id);

CREATE UNIQUE INDEX build_submissions_new_build_idx ON public.build_submissions USING btree (build_id) WHERE (edit_vote_id IS NULL);

CREATE INDEX build_submissions_submitter_idx ON public.build_submissions USING btree (submitter_account_id, submitted_at);

CREATE INDEX build_tag_assignments_created_by_idx ON public.build_tag_assignments USING btree (created_by_account_id);

CREATE INDEX build_tag_assignments_numeric_idx ON public.build_tag_assignments USING btree (tag_id, numeric_value, build_id) WHERE (numeric_value IS NOT NULL);

CREATE INDEX build_tag_assignments_tag_build_idx ON public.build_tag_assignments USING btree (tag_id, build_id);

CREATE INDEX build_tag_assignments_text_idx ON public.build_tag_assignments USING btree (tag_id, text_value, build_id) WHERE (text_value IS NOT NULL);

CREATE INDEX build_version_reports_build_version_idx ON public.build_version_reports USING btree (build_id, version_id, id DESC);

CREATE UNIQUE INDEX build_version_reports_pending_key ON public.build_version_reports USING btree (build_id, version_id, account_id) WHERE (status = 'pending'::text);

CREATE INDEX build_versions_version_idx ON public.build_versions USING btree (version_id);

CREATE INDEX build_vote_sessions_build_idx ON public.build_vote_sessions USING btree (build_id);

CREATE INDEX builds_embedding_hnsw_idx ON public.builds USING hnsw (embedding public.vector_cosine_ops) WHERE (embedding IS NOT NULL);

CREATE INDEX builds_predecessor_idx ON public.builds USING btree (predecessor_id) WHERE (predecessor_id IS NOT NULL);

CREATE INDEX builds_submitter_idx ON public.builds USING btree (submitter_account_id);

CREATE UNIQUE INDEX catalogue_reports_cleanup_revision_key ON public.catalogue_reports USING btree (build_id, cleanup_revision) WHERE (cleanup_revision IS NOT NULL);

CREATE INDEX catalogue_reports_open_idx ON public.catalogue_reports USING btree (build_id, kind, id) WHERE (status = 'open'::text);

CREATE UNIQUE INDEX catalogue_reports_open_record_reporter_key ON public.catalogue_reports USING btree (record_id, reporter_id) WHERE ((status = 'open'::text) AND (record_id IS NOT NULL));

CREATE UNIQUE INDEX catalogue_reports_open_reporter_key ON public.catalogue_reports USING btree (build_id, kind, reporter_id) WHERE (status = 'open'::text);

CREATE INDEX cli_device_enrollments_active_client_idx ON public.cli_device_enrollments USING btree (client_instance_id, expires_at) WHERE ((exchanged_at IS NULL) AND (revoked_at IS NULL));

CREATE INDEX cli_device_enrollments_approved_by_idx ON public.cli_device_enrollments USING btree (approved_by_account_id);

CREATE INDEX cli_devices_account_idx ON public.cli_devices USING btree (account_id, created_at);

CREATE INDEX cli_devices_active_account_idx ON public.cli_devices USING btree (account_id, last_used_at) WHERE (revoked_at IS NULL);

CREATE INDEX cli_session_challenges_active_device_idx ON public.cli_session_challenges USING btree (device_id, expires_at) WHERE (consumed_at IS NULL);

CREATE INDEX cli_sessions_active_device_idx ON public.cli_sessions USING btree (device_id, expires_at) WHERE (revoked_at IS NULL);

CREATE INDEX cli_sessions_device_idx ON public.cli_sessions USING btree (device_id, expires_at);

CREATE INDEX conversation_entries_author_idx ON public.conversation_entries USING btree (author_account_id);

CREATE INDEX conversation_entries_conversation_idx ON public.conversation_entries USING btree (conversation_id, id);

CREATE INDEX conversations_awaiting_idx ON public.conversations USING btree (awaiting, updated_at) WHERE (awaiting IS NOT NULL);

CREATE UNIQUE INDEX conversations_build_key ON public.conversations USING btree (build_id) WHERE (edit_submission_id IS NULL);

CREATE INDEX creator_alias_claims_account_idx ON public.creator_alias_claims USING btree (account_id);

CREATE INDEX creator_alias_claims_resolved_by_idx ON public.creator_alias_claims USING btree (resolved_by_account_id);

CREATE INDEX creator_aliases_normalized_name_prefix_idx ON public.creator_aliases USING btree (normalized_name text_pattern_ops);

CREATE UNIQUE INDEX discord_posts_resource_channel_key ON public.discord_posts USING btree (resource_kind, resource_key, channel_id) WHERE (suppressed_at IS NULL);

CREATE INDEX discord_posts_resource_idx ON public.discord_posts USING btree (resource_kind, resource_key);

CREATE INDEX discord_sync_queue_ready_idx ON public.discord_sync_queue USING btree (available_at) WHERE ((claimed_at IS NULL) AND (dead_at IS NULL));

CREATE INDEX domain_event_deliveries_ready_idx ON public.domain_event_deliveries USING btree (available_at) WHERE ((claimed_at IS NULL) AND (dead_at IS NULL));

CREATE INDEX domain_events_aggregate_idx ON public.domain_events USING btree (aggregate_kind, aggregate_id);

CREATE UNIQUE INDEX door_range_runs_one_active_idx ON public.door_range_runs USING btree (query_id) WHERE is_active;

CREATE INDEX door_span_holders_build_idx ON public.door_span_holders USING btree (build_id);

CREATE INDEX edit_operations_expiry_idx ON public.edit_operations USING btree (expires_at);

CREATE INDEX error_reports_correlation_id_idx ON public.error_reports USING btree (correlation_id);

CREATE INDEX error_reports_expires_at_idx ON public.error_reports USING btree (expires_at);

CREATE INDEX error_reports_occurred_at_idx ON public.error_reports USING btree (occurred_at);

CREATE INDEX error_reports_reference_idx ON public.error_reports USING btree (reference);

CREATE INDEX error_reports_work_lost_idx ON public.error_reports USING btree (occurred_at) WHERE work_lost;

CREATE INDEX generic_vote_sessions_deadline_idx ON public.generic_vote_sessions USING btree (deadline);

CREATE INDEX generic_vote_sessions_guild_idx ON public.generic_vote_sessions USING btree (guild_id);

CREATE INDEX idempotency_requests_expires_at_idx ON public.idempotency_requests USING btree (expires_at);

CREATE INDEX idx_builds_category ON public.builds USING btree (category);

CREATE INDEX idx_builds_submission_time ON public.builds USING btree (submission_time DESC);

CREATE INDEX ix_build_credits_account_id ON public.build_credits USING btree (account_id);

CREATE INDEX ix_build_credits_proposed_account_id ON public.build_credits USING btree (proposed_account_id);

CREATE INDEX ix_build_favourites_build_id ON public.build_favourites USING btree (build_id);

CREATE INDEX ix_build_favourites_newest ON public.build_favourites USING btree (account_id, created_at DESC, build_id DESC);

CREATE INDEX ix_collection_entries_build_id ON public.collection_entries USING btree (build_id);

CREATE INDEX ix_collection_entries_creator_id ON public.collection_entries USING btree (creator_id);

CREATE INDEX ix_collection_entries_record_id ON public.collection_entries USING btree (record_id);

CREATE INDEX ix_collection_entries_tag_id ON public.collection_entries USING btree (tag_id);

CREATE INDEX ix_collections_owner_account_id ON public.collections USING btree (owner_account_id);

CREATE INDEX ix_record_headlines_title_id ON public.record_headlines USING btree (title_id);

CREATE INDEX ix_record_timeline_published_outcomes_publication_id ON public.record_timeline_published_outcomes USING btree (publication_id);

CREATE INDEX ix_runtime_setting_changes_actor_account_id ON public.runtime_setting_changes USING btree (actor_account_id);

CREATE INDEX ix_submission_drafts_inference_run_id ON public.submission_drafts USING btree (inference_run_id);

CREATE INDEX ix_submission_inference_runs_expires_at ON public.submission_inference_runs USING btree (expires_at);

CREATE INDEX ix_submission_inference_runs_owner_account_id ON public.submission_inference_runs USING btree (owner_account_id);

CREATE INDEX media_artifact_objects_cleanup_idx ON public.media_artifact_objects USING btree (available_at) WHERE (deleted_at IS NULL);

CREATE INDEX media_artifact_publications_expiry_idx ON public.media_artifact_publications USING btree (expires_at);

CREATE INDEX media_artifacts_object_key_idx ON public.media_artifacts USING btree (object_key);

CREATE INDEX media_artifacts_sha256_idx ON public.media_artifacts USING btree (sha256);

CREATE INDEX media_draft_references_upload_idx ON public.media_draft_references USING btree (upload_id);

CREATE INDEX media_normalization_jobs_ready_idx ON public.media_normalization_jobs USING btree (available_at) WHERE (status = ANY (ARRAY['pending'::text, 'claimed'::text]));

CREATE INDEX media_normalization_jobs_terminal_idx ON public.media_normalization_jobs USING btree (upload_id) WHERE (status = ANY (ARRAY['completed'::text, 'dead'::text, 'discarded'::text]));

CREATE INDEX media_uploads_draft_idx ON public.media_uploads USING btree (draft_id, created_at);

CREATE INDEX media_uploads_raw_cleanup_idx ON public.media_uploads USING btree (created_at) WHERE (raw_deleted_at IS NULL);

CREATE INDEX messages_guild_idx ON public.messages USING btree (guild_id);

CREATE INDEX minecraft_paper_installations_owner_idx ON public.minecraft_paper_installations USING btree (owner_account_id, created_at);

CREATE INDEX minecraft_paper_installations_public_idx ON public.minecraft_paper_installations USING btree (created_at) WHERE (public_profile_enabled AND (revoked_at IS NULL));

CREATE INDEX minecraft_player_challenges_active_lookup_idx ON public.minecraft_player_challenges USING btree (origin, java_uuid, installation_id, expires_at) WHERE ((exchanged_at IS NULL) AND (revoked_at IS NULL));

CREATE INDEX minecraft_player_challenges_approved_by_idx ON public.minecraft_player_challenges USING btree (approved_by_account_id);

CREATE INDEX minecraft_player_grants_account_idx ON public.minecraft_player_grants USING btree (account_id, expires_at);

CREATE INDEX minecraft_player_grants_active_installation_idx ON public.minecraft_player_grants USING btree (installation_id, expires_at) WHERE (revoked_at IS NULL);

CREATE INDEX notification_deliveries_account_idx ON public.notification_deliveries USING btree (account_id);

CREATE INDEX notification_deliveries_ready_idx ON public.notification_deliveries USING btree (available_at) WHERE ((claimed_at IS NULL) AND (dead_at IS NULL) AND (sent_at IS NULL));

CREATE INDEX notification_subscriptions_account_idx ON public.notification_subscriptions USING btree (account_id, created_at);

CREATE INDEX notification_subscriptions_creator_idx ON public.notification_subscriptions USING btree (creator_id);

CREATE UNIQUE INDEX notification_subscriptions_creator_key ON public.notification_subscriptions USING btree (account_id, creator_id) WHERE (enabled AND (creator_id IS NOT NULL));

CREATE UNIQUE INDEX notification_subscriptions_filter_key ON public.notification_subscriptions USING btree (account_id, kind, filter) WHERE (enabled AND (filter IS NOT NULL));

CREATE INDEX notification_subscriptions_record_idx ON public.notification_subscriptions USING btree (record_id);

CREATE UNIQUE INDEX notification_subscriptions_record_key ON public.notification_subscriptions USING btree (account_id, record_id, record_scope) WHERE (enabled AND (record_id IS NOT NULL));

CREATE UNIQUE INDEX notification_subscriptions_search_key ON public.notification_subscriptions USING btree (account_id, search_query) WHERE (enabled AND (search_query IS NOT NULL));

CREATE INDEX notifications_account_inbox_idx ON public.notifications USING btree (account_id, id);

CREATE INDEX notifications_created_idx ON public.notifications USING btree (created_at);

CREATE INDEX notifications_event_idx ON public.notifications USING btree (event_id);

CREATE INDEX permission_audit_log_actor_idx ON public.permission_audit_log USING btree (actor_account_id);

CREATE INDEX permission_audit_log_by_subject ON public.permission_audit_log USING btree (subject_kind, subject_id);

CREATE INDEX permission_audit_log_recent ON public.permission_audit_log USING btree (at);

CREATE UNIQUE INDEX permission_grants_account_unique ON public.permission_grants USING btree (subject_account_id, pattern, scope_guild_id) NULLS NOT DISTINCT WHERE (subject_account_id IS NOT NULL);

CREATE INDEX permission_grants_by_account ON public.permission_grants USING btree (subject_account_id) WHERE (subject_account_id IS NOT NULL);

CREATE INDEX permission_grants_by_role ON public.permission_grants USING btree (subject_guild_id, subject_role_id) WHERE (subject_role_id IS NOT NULL);

CREATE INDEX permission_grants_granted_by_idx ON public.permission_grants USING btree (granted_by_account_id);

CREATE UNIQUE INDEX permission_grants_role_unique ON public.permission_grants USING btree (subject_role_id, pattern, scope_guild_id) NULLS NOT DISTINCT WHERE (subject_role_id IS NOT NULL);

CREATE UNIQUE INDEX permission_role_assignments_account_unique ON public.permission_role_assignments USING btree (subject_account_id, role_id, scope_guild_id) NULLS NOT DISTINCT WHERE (subject_account_id IS NOT NULL);

CREATE INDEX permission_role_assignments_by_account ON public.permission_role_assignments USING btree (subject_account_id) WHERE (subject_account_id IS NOT NULL);

CREATE INDEX permission_role_assignments_by_role ON public.permission_role_assignments USING btree (subject_guild_id, subject_role_id) WHERE (subject_role_id IS NOT NULL);

CREATE INDEX permission_role_assignments_granted_by_idx ON public.permission_role_assignments USING btree (granted_by_account_id);

CREATE INDEX permission_role_assignments_role_idx ON public.permission_role_assignments USING btree (role_id);

CREATE UNIQUE INDEX permission_role_assignments_role_unique ON public.permission_role_assignments USING btree (subject_role_id, role_id, scope_guild_id) NULLS NOT DISTINCT WHERE (subject_role_id IS NOT NULL);

CREATE INDEX permission_role_includes_added_by_idx ON public.permission_role_includes USING btree (added_by_account_id);

CREATE INDEX permission_role_includes_included_idx ON public.permission_role_includes USING btree (included_role_id);

CREATE INDEX permission_role_patterns_added_by_idx ON public.permission_role_patterns USING btree (added_by_account_id);

CREATE INDEX permission_roles_created_by_idx ON public.permission_roles USING btree (created_by_account_id);

CREATE INDEX public_account_redirects_target_idx ON public.public_account_redirects USING btree (target_account_id);

CREATE INDEX record_categories_series_idx ON public.record_categories USING btree (build_kind, edition, orientation, type_ids, type_names, restriction_ids, restriction_values, id);

CREATE INDEX record_category_memberships_builds_idx ON public.record_category_memberships USING gin (build_ids);

CREATE INDEX record_computation_runs_started_idx ON public.record_computation_runs USING btree (started_at);

CREATE INDEX record_drift_run_id_idx ON public.record_drift USING btree (run_id);

CREATE INDEX record_drift_title_idx ON public.record_drift USING btree (title_id);

CREATE INDEX record_recompute_queue_build_idx ON public.record_recompute_queue USING btree (build_id);

CREATE INDEX record_recompute_queue_kind_idx ON public.record_recompute_queue USING btree (build_kind);

CREATE INDEX record_recompute_queue_ready_idx ON public.record_recompute_queue USING btree (available_at) WHERE (claimed_at IS NULL);

CREATE INDEX record_recompute_queue_title_idx ON public.record_recompute_queue USING btree (title_id);

CREATE UNIQUE INDEX record_timeline_current_all_time_key ON public.record_timeline_current USING btree (title_id) WHERE (releases IS NULL);

CREATE INDEX record_timeline_current_category_idx ON public.record_timeline_current USING btree (category_id);

CREATE INDEX record_timeline_current_outcome_idx ON public.record_timeline_current USING btree (outcome_id);

CREATE INDEX record_timeline_outcome_builds_build_idx ON public.record_timeline_outcome_builds USING btree (build_id);

CREATE INDEX record_timeline_periods_outcome_idx ON public.record_timeline_periods USING btree (outcome_id);

CREATE INDEX record_timeline_publications_gains_idx ON public.record_timeline_publications USING btree (published_at) WHERE gains_holder;

CREATE INDEX record_timeline_publications_title_time_idx ON public.record_timeline_publications USING btree (title_id, published_at, id);

CREATE INDEX record_timeline_published_outcomes_outcome_idx ON public.record_timeline_published_outcomes USING btree (outcome_id);

CREATE UNIQUE INDEX saved_filters_default_key ON public.saved_filters USING btree (account_id, listing) WHERE is_default;

CREATE INDEX schematic_jobs_expiry_idx ON public.schematic_jobs USING btree (expires_at) WHERE (expires_at IS NOT NULL);

CREATE INDEX schematic_jobs_ready_idx ON public.schematic_jobs USING btree (available_at) WHERE ((completed_at IS NULL) AND (dead_at IS NULL));

CREATE INDEX schematic_preview_objects_cleanup_idx ON public.schematic_preview_objects USING btree (last_seen_at);

CREATE INDEX schematic_render_queue_ready_idx ON public.schematic_render_queue USING btree (available_at) WHERE ((claimed_at IS NULL) AND (dead_at IS NULL));

CREATE INDEX search_documents_catalogue_order_idx ON public.search_documents USING btree (resource_kind, catalogue_order, normalized_title, id);

CREATE INDEX search_documents_embedding_hnsw_idx ON public.search_documents USING hnsw (embedding public.vector_cosine_ops) WHERE (embedding IS NOT NULL);

CREATE INDEX search_documents_scope_idx ON public.search_documents USING btree (resource_kind, status);

CREATE INDEX search_documents_search_vector_idx ON public.search_documents USING gin (search_vector);

CREATE INDEX search_embedding_queue_ready_idx ON public.search_embedding_queue USING btree (available_at) WHERE ((claimed_at IS NULL) AND (dead_at IS NULL));

CREATE INDEX search_projection_queue_ready_idx ON public.search_projection_queue USING btree (available_at) WHERE ((claimed_at IS NULL) AND (dead_at IS NULL));

CREATE INDEX search_terms_grams_idx ON public.search_terms USING gin (grams);

CREATE INDEX search_terms_prefix_idx ON public.search_terms USING btree (term text_pattern_ops);

CREATE INDEX search_values_boolean_idx ON public.search_values USING btree (field_name, boolean_value) WHERE (boolean_value IS NOT NULL);

CREATE INDEX search_values_document_keyword_idx ON public.search_values USING btree (field_name, normalized_text, document_id) WHERE ((holder_build_id IS NULL) AND (normalized_text IS NOT NULL));

CREATE INDEX search_values_holder_idx ON public.search_values USING btree (document_id, holder_build_id, field_name) WHERE (holder_build_id IS NOT NULL);

CREATE INDEX search_values_keyword_idx ON public.search_values USING btree (field_name, normalized_text) WHERE (normalized_text IS NOT NULL);

CREATE INDEX search_values_numeric_idx ON public.search_values USING btree (field_name, numeric_value) WHERE (numeric_value IS NOT NULL);

CREATE INDEX search_values_term_vector_idx ON public.search_values USING gin (term_vector);

CREATE INDEX search_values_text_prefix_idx ON public.search_values USING btree (field_name, lower(text_value) text_pattern_ops) WHERE (text_value IS NOT NULL);

CREATE INDEX search_values_timestamp_idx ON public.search_values USING btree (field_name, timestamp_value) WHERE (timestamp_value IS NOT NULL);

CREATE UNIQUE INDEX starboard_emojis_position_key ON public.starboard_emojis USING btree (starboard_id, "position");

CREATE INDEX starboard_entries_origin_message_idx ON public.starboard_entries USING btree (origin_message_id);

CREATE INDEX starboard_entries_score_idx ON public.starboard_entries USING btree (starboard_id, score DESC);

CREATE INDEX starboard_sources_guild_idx ON public.starboard_sources USING btree (guild_id);

CREATE INDEX starboard_votes_origin_message_idx ON public.starboard_votes USING btree (origin_message_id);

CREATE INDEX starboard_votes_target_author_created_idx ON public.starboard_votes USING btree (starboard_id, target_author_id, created_at);

CREATE UNIQUE INDEX starboards_guild_name_key ON public.starboards USING btree (guild_id, lower(name)) WHERE (NOT archived);

CREATE INDEX submission_draft_changes_actor_idx ON public.submission_draft_changes USING btree (actor_account_id, applied_at);

CREATE INDEX submission_draft_editors_account_idx ON public.submission_draft_editors USING btree (account_id, draft_id);

CREATE UNIQUE INDEX submission_draft_schematics_one_primary ON public.submission_draft_schematics USING btree (draft_id) WHERE is_primary;

CREATE INDEX submission_draft_schematics_source_idx ON public.submission_draft_schematics USING btree (source_id);

CREATE INDEX submission_drafts_actor_idx ON public.submission_drafts USING btree (submission_actor_account_id) WHERE (submission_actor_account_id IS NOT NULL);

CREATE INDEX submission_drafts_expiry_idx ON public.submission_drafts USING btree (expires_at) WHERE (status = ANY (ARRAY['editing'::text, 'processing'::text, 'needs_attention'::text]));

CREATE INDEX submission_drafts_inferred_expiry_idx ON public.submission_drafts USING btree (expires_at) WHERE inferred;

CREATE INDEX submission_drafts_owner_updated_idx ON public.submission_drafts USING btree (owner_account_id, updated_at);

CREATE INDEX submission_drafts_preparation_ready_idx ON public.submission_drafts USING btree (preparation_retry_at) WHERE (preparation_retry_at IS NOT NULL);

CREATE INDEX submission_drafts_source_installation_idx ON public.submission_drafts USING btree (source_installation_id) WHERE (source_installation_id IS NOT NULL);

CREATE INDEX submission_finalization_jobs_actor_idx ON public.submission_finalization_jobs USING btree (requested_by_account_id) WHERE (requested_by_account_id IS NOT NULL);

CREATE INDEX submission_finalization_jobs_attention_idx ON public.submission_finalization_jobs USING btree (attention_at) WHERE (status = 'needs_attention'::text);

CREATE UNIQUE INDEX submission_finalization_jobs_one_active_attempt ON public.submission_finalization_jobs USING btree (draft_id) WHERE (status = ANY (ARRAY['pending'::text, 'claimed'::text]));

CREATE INDEX submission_finalization_jobs_ready_idx ON public.submission_finalization_jobs USING btree (available_at) WHERE (status = ANY (ARRAY['pending'::text, 'claimed'::text]));

CREATE INDEX submission_finalization_results_build_idx ON public.submission_finalization_results USING btree (build_id);

CREATE INDEX submission_receipt_media_upload_idx ON public.submission_receipt_media USING btree (upload_id);

CREATE INDEX submission_revision_proposals_actor_idx ON public.submission_revision_proposals USING btree (requested_by_account_id);

CREATE INDEX submission_revision_proposals_approver_idx ON public.submission_revision_proposals USING btree (approved_by_account_id);

CREATE INDEX submission_revision_proposals_build_idx ON public.submission_revision_proposals USING btree (build_id);

CREATE INDEX submission_revision_proposals_expiry_idx ON public.submission_revision_proposals USING btree (expires_at);

CREATE INDEX submission_revision_proposals_owner_idx ON public.submission_revision_proposals USING btree (owner_account_id);

CREATE INDEX submission_revision_proposals_run_idx ON public.submission_revision_proposals USING btree (run_id);

CREATE INDEX submission_revision_proposals_source_idx ON public.submission_revision_proposals USING btree (source_message_id);

CREATE INDEX submission_schematic_sources_actor_idx ON public.submission_schematic_sources USING btree (uploaded_by_account_id);

CREATE INDEX submission_schematic_sources_cleanup_idx ON public.submission_schematic_sources USING btree (updated_at) WHERE (state <> 'deleted'::text);

CREATE INDEX submission_schematic_sources_owner_idx ON public.submission_schematic_sources USING btree (owner_account_id);

CREATE INDEX tag_aliases_normalized_idx ON public.tag_aliases USING btree (normalized_alias);

CREATE INDEX tag_definitions_created_by_idx ON public.tag_definitions USING btree (created_by_account_id);

CREATE INDEX tag_definitions_lookup_idx ON public.tag_definitions USING btree (normalized_name, semantic_kind);

CREATE UNIQUE INDEX tag_definitions_query_name_key ON public.tag_definitions USING btree (query_name) WHERE ((moderation_status <> 'rejected'::text) AND (NOT withdrawn));

CREATE INDEX tag_relations_target_idx ON public.tag_relations USING btree (target_tag_id);

CREATE INDEX tag_review_actions_tag_id_idx ON public.tag_review_actions USING btree (tag_id);

CREATE INDEX tag_slugs_tag_id_idx ON public.tag_slugs USING btree (tag_id);

CREATE INDEX title_definition_tags_lookup_idx ON public.title_definition_tags USING btree (tag_role, tag_id);

CREATE INDEX title_definitions_latest_idx ON public.title_definitions USING btree (title_id, id);

CREATE UNIQUE INDEX verification_codes_valid_code_key ON public.verification_codes USING btree (code) WHERE valid;

CREATE UNIQUE INDEX versions_label_key ON public.versions USING btree (edition, lower(label));

CREATE INDEX vote_ballot_events_account_idx ON public.vote_ballot_events USING btree (account_id);

CREATE INDEX vote_ballot_events_session_idx ON public.vote_ballot_events USING btree (vote_session_id, id);

CREATE INDEX vote_sessions_author_idx ON public.vote_sessions USING btree (author_account_id);

CREATE INDEX votes_account_idx ON public.votes USING btree (account_id);

CREATE UNIQUE INDEX votes_session_account_key ON public.votes USING btree (vote_session_id, account_id) WHERE (account_id IS NOT NULL);

CREATE UNIQUE INDEX votes_session_discord_user_key ON public.votes USING btree (vote_session_id, discord_user_id) WHERE (discord_user_id IS NOT NULL);

CREATE INDEX web_sessions_account_idx ON public.web_sessions USING btree (account_id);

CREATE INDEX web_sessions_active_idx ON public.web_sessions USING btree (expires_at) WHERE (revoked_at IS NULL);

CREATE INDEX work_activity_claim_idx ON public.work_activity USING btree (acquired_claim) WHERE (acquired_claim IS NOT NULL);

CREATE INDEX work_activity_expiry_idx ON public.work_activity USING btree (occurred_at, id);

CREATE INDEX work_activity_invocation_idx ON public.work_activity USING btree (invocation_id);

CREATE INDEX work_activity_item_idx ON public.work_activity USING btree (relation, item, id);

CREATE STATISTICS public.search_values_numeric_stats (mcv) ON field_name, numeric_value FROM public.search_values;

CREATE STATISTICS public.search_values_text_stats (mcv) ON field_name, normalized_text FROM public.search_values;

CREATE TRIGGER account_identities_enqueue_credited_builds AFTER INSERT OR DELETE OR UPDATE OF account_id, provider, subject, is_public ON public.account_identities FOR EACH ROW EXECUTE FUNCTION public.enqueue_identity_credited_builds();

CREATE TRIGGER accounts_redact_build_history AFTER UPDATE OF deleted_at ON public.accounts FOR EACH ROW WHEN (((old.deleted_at IS NULL) AND (new.deleted_at IS NOT NULL))) EXECUTE FUNCTION public.redact_deleted_account_build_history();

CREATE TRIGGER build_compatible_versions_enqueue_build_change AFTER INSERT OR DELETE OR UPDATE ON public.build_compatible_versions FOR EACH ROW EXECUTE FUNCTION public.enqueue_build_change();

CREATE TRIGGER build_credits_capture_edit BEFORE INSERT OR DELETE OR UPDATE ON public.build_credits FOR EACH ROW EXECUTE FUNCTION public.capture_build_edit_trigger();

CREATE TRIGGER build_credits_enqueue_build_change AFTER INSERT OR DELETE OR UPDATE ON public.build_credits FOR EACH ROW EXECUTE FUNCTION public.enqueue_build_change();

CREATE TRIGGER build_credits_reject_truncate BEFORE TRUNCATE ON public.build_credits FOR EACH STATEMENT EXECUTE FUNCTION public.capture_build_edit_trigger();

CREATE CONSTRAINT TRIGGER build_edit_finalize AFTER INSERT ON public.build_edit_pending DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.finish_build_edit_trigger();

CREATE TRIGGER build_edit_history_immutable BEFORE DELETE OR UPDATE OR TRUNCATE ON public.build_edit_history FOR EACH STATEMENT EXECUTE FUNCTION public.reject_build_history_mutation();

CREATE TRIGGER build_edit_history_work_activity AFTER INSERT ON public.build_edit_history FOR EACH ROW EXECUTE FUNCTION public.record_work_activity('fact', 'id');

CREATE TRIGGER build_history_states_immutable BEFORE DELETE OR UPDATE OR TRUNCATE ON public.build_history_states FOR EACH STATEMENT EXECUTE FUNCTION public.reject_build_history_mutation();

CREATE TRIGGER build_links_capture_edit BEFORE INSERT OR DELETE OR UPDATE ON public.build_links FOR EACH ROW EXECUTE FUNCTION public.capture_build_edit_trigger();

CREATE TRIGGER build_links_enqueue_build_change AFTER INSERT OR DELETE OR UPDATE ON public.build_links FOR EACH ROW EXECUTE FUNCTION public.enqueue_build_change();

CREATE TRIGGER build_links_reject_truncate BEFORE TRUNCATE ON public.build_links FOR EACH STATEMENT EXECUTE FUNCTION public.capture_build_edit_trigger();

CREATE TRIGGER build_schematics_capture_edit BEFORE INSERT OR DELETE OR UPDATE ON public.build_schematics FOR EACH ROW EXECUTE FUNCTION public.capture_build_edit_trigger();

CREATE TRIGGER build_schematics_reject_truncate BEFORE TRUNCATE ON public.build_schematics FOR EACH STATEMENT EXECUTE FUNCTION public.capture_build_edit_trigger();

CREATE TRIGGER build_source_messages_capture_edit BEFORE INSERT OR DELETE OR UPDATE ON public.build_source_messages FOR EACH ROW EXECUTE FUNCTION public.capture_build_edit_trigger();

CREATE TRIGGER build_source_messages_reject_truncate BEFORE TRUNCATE ON public.build_source_messages FOR EACH STATEMENT EXECUTE FUNCTION public.capture_build_edit_trigger();

CREATE TRIGGER build_tag_assignments_capture_edit BEFORE INSERT OR DELETE OR UPDATE ON public.build_tag_assignments FOR EACH ROW EXECUTE FUNCTION public.capture_build_edit_trigger();

CREATE TRIGGER build_tag_assignments_enqueue_build_change AFTER INSERT OR DELETE OR UPDATE ON public.build_tag_assignments FOR EACH ROW EXECUTE FUNCTION public.enqueue_build_change();

CREATE TRIGGER build_tag_assignments_reject_truncate BEFORE TRUNCATE ON public.build_tag_assignments FOR EACH STATEMENT EXECUTE FUNCTION public.capture_build_edit_trigger();

CREATE TRIGGER build_versions_capture_edit BEFORE INSERT OR DELETE OR UPDATE ON public.build_versions FOR EACH ROW EXECUTE FUNCTION public.capture_build_edit_trigger();

CREATE TRIGGER build_versions_compatibility_refresh AFTER INSERT OR DELETE OR UPDATE ON public.build_versions FOR EACH ROW EXECUTE FUNCTION public.refresh_compatibility_after_version_claim();

CREATE TRIGGER build_versions_enqueue_build_change AFTER INSERT OR DELETE OR UPDATE ON public.build_versions FOR EACH ROW EXECUTE FUNCTION public.enqueue_build_change();

CREATE TRIGGER build_versions_reject_truncate BEFORE TRUNCATE ON public.build_versions FOR EACH STATEMENT EXECUTE FUNCTION public.capture_build_edit_trigger();

CREATE TRIGGER build_vote_sessions_delete_vote_session AFTER DELETE ON public.build_vote_sessions FOR EACH ROW EXECUTE FUNCTION public.delete_vote_session_after_build_vote_session_delete();

CREATE CONSTRAINT TRIGGER build_vote_sessions_kind_subtype_check AFTER INSERT OR DELETE OR UPDATE ON public.build_vote_sessions DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.enforce_vote_session_kind_subtype();

CREATE TRIGGER builds_capture_edit BEFORE INSERT OR DELETE OR UPDATE ON public.builds FOR EACH ROW EXECUTE FUNCTION public.capture_build_edit_trigger();

CREATE CONSTRAINT TRIGGER builds_category_subtype_check AFTER INSERT OR UPDATE OF id, category ON public.builds DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.enforce_build_category_subtype();

CREATE TRIGGER builds_emit_domain_event AFTER INSERT OR UPDATE OF submission_status ON public.builds FOR EACH ROW EXECUTE FUNCTION public.emit_domain_event();

CREATE TRIGGER builds_enqueue_build_change AFTER INSERT OR DELETE ON public.builds FOR EACH ROW EXECUTE FUNCTION public.enqueue_build_change();

CREATE TRIGGER builds_enqueue_build_change_on_update AFTER UPDATE ON public.builds FOR EACH ROW WHEN (((to_jsonb(old.*) - ARRAY['embedding'::text, 'locked_at'::text, 'lock_token'::text, 'lock_expires_at'::text]) IS DISTINCT FROM (to_jsonb(new.*) - ARRAY['embedding'::text, 'locked_at'::text, 'lock_token'::text, 'lock_expires_at'::text]))) EXECUTE FUNCTION public.enqueue_build_change();

CREATE TRIGGER builds_reject_truncate BEFORE TRUNCATE ON public.builds FOR EACH STATEMENT EXECUTE FUNCTION public.capture_build_edit_trigger();

CREATE TRIGGER collection_entry_removed AFTER DELETE ON public.collection_entries FOR EACH ROW EXECUTE FUNCTION public.bump_collection_membership_revision();

CREATE TRIGGER collection_entry_retargeted
    AFTER UPDATE OF build_id, record_id, creator_id, tag_id ON public.collection_entries
    FOR EACH ROW
    WHEN ((OLD.build_id, OLD.record_id, OLD.creator_id, OLD.tag_id)
        IS DISTINCT FROM (NEW.build_id, NEW.record_id, NEW.creator_id, NEW.tag_id))
    EXECUTE FUNCTION public.bump_collection_membership_revision();

CREATE TRIGGER creator_aliases_capture_edit BEFORE INSERT OR DELETE OR UPDATE ON public.creator_aliases FOR EACH ROW EXECUTE FUNCTION public.capture_build_edit_trigger();

CREATE TRIGGER creator_aliases_enqueue_search AFTER INSERT OR DELETE OR UPDATE ON public.creator_aliases FOR EACH ROW EXECUTE FUNCTION public.enqueue_metadata_search_projection();

CREATE TRIGGER creator_aliases_reject_truncate BEFORE TRUNCATE ON public.creator_aliases FOR EACH STATEMENT EXECUTE FUNCTION public.capture_build_edit_trigger();

CREATE CONSTRAINT TRIGGER delete_log_vote_sessions_kind_subtype_check AFTER INSERT OR DELETE OR UPDATE ON public.delete_log_vote_sessions DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.enforce_vote_session_kind_subtype();

CREATE TRIGGER discord_sync_queue_work_activity AFTER INSERT OR DELETE OR UPDATE ON public.discord_sync_queue FOR EACH ROW EXECUTE FUNCTION public.record_work_activity('queue', 'id');

CREATE TRIGGER domain_event_deliveries_work_activity AFTER INSERT OR DELETE OR UPDATE ON public.domain_event_deliveries FOR EACH ROW EXECUTE FUNCTION public.record_work_activity('queue', 'event_id', 'consumer');

CREATE TRIGGER domain_events_work_activity AFTER INSERT ON public.domain_events FOR EACH ROW EXECUTE FUNCTION public.record_work_activity('fact', 'id');

CREATE TRIGGER door_range_recompute_queue_work_activity AFTER INSERT OR DELETE OR UPDATE ON public.door_range_recompute_queue FOR EACH ROW EXECUTE FUNCTION public.record_work_activity('queue', 'query_id');

CREATE TRIGGER door_range_snapshots_immutable BEFORE UPDATE ON public.door_range_snapshots FOR EACH ROW EXECUTE FUNCTION public.reject_door_range_snapshot_mutation();

CREATE TRIGGER door_region_attempts_immutable BEFORE DELETE OR UPDATE OR TRUNCATE ON public.door_region_attempts FOR EACH STATEMENT EXECUTE FUNCTION public.reject_title_ledger_mutation();

CREATE TRIGGER door_region_snapshots_immutable BEFORE DELETE OR UPDATE OR TRUNCATE ON public.door_region_snapshots FOR EACH STATEMENT EXECUTE FUNCTION public.reject_title_ledger_mutation();

CREATE TRIGGER doors_capture_edit BEFORE INSERT OR DELETE OR UPDATE ON public.doors FOR EACH ROW EXECUTE FUNCTION public.capture_build_edit_trigger();

CREATE CONSTRAINT TRIGGER doors_category_subtype_check AFTER INSERT OR DELETE OR UPDATE OF build_id ON public.doors DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.enforce_build_category_subtype();

CREATE TRIGGER doors_enqueue_build_change AFTER INSERT OR DELETE OR UPDATE ON public.doors FOR EACH ROW EXECUTE FUNCTION public.enqueue_build_change();

CREATE TRIGGER doors_reject_truncate BEFORE TRUNCATE ON public.doors FOR EACH STATEMENT EXECUTE FUNCTION public.capture_build_edit_trigger();

CREATE TRIGGER edit_operations_work_activity AFTER INSERT ON public.edit_operations FOR EACH ROW EXECUTE FUNCTION public.record_work_activity('fact', 'id');

CREATE TRIGGER entrances_capture_edit BEFORE INSERT OR DELETE OR UPDATE ON public.entrances FOR EACH ROW EXECUTE FUNCTION public.capture_build_edit_trigger();

CREATE CONSTRAINT TRIGGER entrances_category_subtype_check AFTER INSERT OR DELETE OR UPDATE OF build_id ON public.entrances DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.enforce_build_category_subtype();

CREATE TRIGGER entrances_enqueue_build_change AFTER INSERT OR DELETE OR UPDATE ON public.entrances FOR EACH ROW EXECUTE FUNCTION public.enqueue_build_change();

CREATE TRIGGER entrances_reject_truncate BEFORE TRUNCATE ON public.entrances FOR EACH STATEMENT EXECUTE FUNCTION public.capture_build_edit_trigger();

CREATE TRIGGER extenders_capture_edit BEFORE INSERT OR DELETE OR UPDATE ON public.extenders FOR EACH ROW EXECUTE FUNCTION public.capture_build_edit_trigger();

CREATE CONSTRAINT TRIGGER extenders_category_subtype_check AFTER INSERT OR DELETE OR UPDATE OF build_id ON public.extenders DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.enforce_build_category_subtype();

CREATE TRIGGER extenders_enqueue_build_change AFTER INSERT OR DELETE OR UPDATE ON public.extenders FOR EACH ROW EXECUTE FUNCTION public.enqueue_build_change();

CREATE TRIGGER extenders_reject_truncate BEFORE TRUNCATE ON public.extenders FOR EACH STATEMENT EXECUTE FUNCTION public.capture_build_edit_trigger();

CREATE CONSTRAINT TRIGGER generic_vote_sessions_kind_subtype_check AFTER INSERT OR DELETE OR UPDATE ON public.generic_vote_sessions DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.enforce_vote_session_kind_subtype();

CREATE TRIGGER media_normalization_jobs_notify_worker AFTER INSERT ON public.media_normalization_jobs FOR EACH STATEMENT EXECUTE FUNCTION public.notify_worker_jobs();

CREATE TRIGGER media_normalization_jobs_work_activity AFTER INSERT OR DELETE OR UPDATE ON public.media_normalization_jobs FOR EACH ROW EXECUTE FUNCTION public.record_work_activity('queue', 'upload_id');

CREATE TRIGGER messages_enqueue_build_source_preview_sync AFTER UPDATE OF content, deleted_at, channel_id, guild_id ON public.messages FOR EACH ROW WHEN (((old.content IS DISTINCT FROM new.content) OR (old.deleted_at IS DISTINCT FROM new.deleted_at) OR (old.channel_id IS DISTINCT FROM new.channel_id) OR (old.guild_id IS DISTINCT FROM new.guild_id))) EXECUTE FUNCTION public.enqueue_build_source_preview_sync();

CREATE TRIGGER messages_enqueue_starboard_sync AFTER UPDATE OF deleted_at ON public.messages FOR EACH ROW WHEN ((old.deleted_at IS DISTINCT FROM new.deleted_at)) EXECUTE FUNCTION public.enqueue_starboard_sync();

CREATE TRIGGER notification_deliveries_work_activity AFTER INSERT OR DELETE OR UPDATE ON public.notification_deliveries FOR EACH ROW EXECUTE FUNCTION public.record_work_activity('queue', 'id');

CREATE TRIGGER other_builds_capture_edit BEFORE INSERT OR DELETE OR UPDATE ON public.other_builds FOR EACH ROW EXECUTE FUNCTION public.capture_build_edit_trigger();

CREATE CONSTRAINT TRIGGER other_builds_category_subtype_check AFTER INSERT OR DELETE OR UPDATE OF build_id ON public.other_builds DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.enforce_build_category_subtype();

CREATE TRIGGER other_builds_reject_truncate BEFORE TRUNCATE ON public.other_builds FOR EACH STATEMENT EXECUTE FUNCTION public.capture_build_edit_trigger();

CREATE TRIGGER permission_grants_bump_epoch BEFORE INSERT OR DELETE OR UPDATE ON public.permission_grants FOR EACH STATEMENT EXECUTE FUNCTION public.bump_permission_epoch();

CREATE TRIGGER permission_role_assignments_bump_epoch BEFORE INSERT OR DELETE OR UPDATE ON public.permission_role_assignments FOR EACH STATEMENT EXECUTE FUNCTION public.bump_permission_epoch();

CREATE CONSTRAINT TRIGGER permission_role_includes_acyclic AFTER INSERT OR UPDATE ON public.permission_role_includes NOT DEFERRABLE INITIALLY IMMEDIATE FOR EACH ROW EXECUTE FUNCTION public.check_permission_role_include_cycle();

CREATE TRIGGER permission_role_includes_bump_epoch BEFORE INSERT OR DELETE OR UPDATE ON public.permission_role_includes FOR EACH STATEMENT EXECUTE FUNCTION public.bump_permission_epoch();

CREATE TRIGGER permission_role_patterns_bump_epoch BEFORE INSERT OR DELETE OR UPDATE ON public.permission_role_patterns FOR EACH STATEMENT EXECUTE FUNCTION public.bump_permission_epoch();

CREATE TRIGGER permission_roles_bump_epoch BEFORE INSERT OR DELETE OR UPDATE ON public.permission_roles FOR EACH STATEMENT EXECUTE FUNCTION public.bump_permission_epoch();

CREATE TRIGGER record_recompute_queue_enqueue_ranges AFTER INSERT OR UPDATE OF enqueued_at ON public.record_recompute_queue FOR EACH ROW EXECUTE FUNCTION public.enqueue_registered_door_ranges();

CREATE TRIGGER record_recompute_queue_work_activity AFTER INSERT OR DELETE OR UPDATE ON public.record_recompute_queue FOR EACH ROW EXECUTE FUNCTION public.record_work_activity('queue', 'id');

CREATE TRIGGER record_timeline_current_enqueue_search_delete AFTER DELETE ON public.record_timeline_current REFERENCING OLD TABLE AS old_rows FOR EACH STATEMENT EXECUTE FUNCTION public.enqueue_timeline_search();

CREATE TRIGGER record_timeline_current_enqueue_search_insert AFTER INSERT ON public.record_timeline_current REFERENCING NEW TABLE AS new_rows FOR EACH STATEMENT EXECUTE FUNCTION public.enqueue_timeline_search();

CREATE TRIGGER record_timeline_current_enqueue_search_update AFTER UPDATE ON public.record_timeline_current REFERENCING OLD TABLE AS old_rows NEW TABLE AS new_rows FOR EACH STATEMENT EXECUTE FUNCTION public.enqueue_timeline_search();

CREATE TRIGGER record_timeline_publications_immutable BEFORE DELETE OR UPDATE OR TRUNCATE ON public.record_timeline_publications FOR EACH STATEMENT EXECUTE FUNCTION public.reject_title_ledger_mutation();

CREATE TRIGGER record_timeline_published_outcomes_immutable BEFORE DELETE OR UPDATE OR TRUNCATE ON public.record_timeline_published_outcomes FOR EACH STATEMENT EXECUTE FUNCTION public.reject_title_ledger_mutation();

CREATE TRIGGER record_version_aliases_enqueue_search_delete AFTER DELETE ON public.record_version_aliases REFERENCING OLD TABLE AS old_rows FOR EACH STATEMENT EXECUTE FUNCTION public.enqueue_alias_search();

CREATE TRIGGER record_version_aliases_enqueue_search_insert AFTER INSERT ON public.record_version_aliases REFERENCING NEW TABLE AS new_rows FOR EACH STATEMENT EXECUTE FUNCTION public.enqueue_alias_search();

CREATE TRIGGER record_version_aliases_enqueue_search_update AFTER UPDATE ON public.record_version_aliases REFERENCING OLD TABLE AS old_rows NEW TABLE AS new_rows FOR EACH STATEMENT EXECUTE FUNCTION public.enqueue_alias_search();

CREATE TRIGGER schematic_jobs_notify_worker AFTER INSERT ON public.schematic_jobs FOR EACH STATEMENT EXECUTE FUNCTION public.notify_worker_jobs();

CREATE TRIGGER schematic_jobs_work_activity AFTER INSERT OR DELETE OR UPDATE ON public.schematic_jobs FOR EACH ROW EXECUTE FUNCTION public.record_work_activity('queue', 'id');

CREATE TRIGGER schematic_render_queue_notify_worker AFTER INSERT ON public.schematic_render_queue FOR EACH STATEMENT EXECUTE FUNCTION public.notify_worker_jobs();

CREATE TRIGGER schematic_render_queue_work_activity AFTER INSERT OR DELETE OR UPDATE ON public.schematic_render_queue FOR EACH ROW EXECUTE FUNCTION public.record_work_activity('queue', 'build_id');

CREATE TRIGGER search_documents_enqueue_dependents_delete AFTER DELETE ON public.search_documents REFERENCING OLD TABLE AS old_rows FOR EACH STATEMENT EXECUTE FUNCTION public.enqueue_dependent_record_search();

CREATE TRIGGER search_documents_enqueue_dependents_insert AFTER INSERT ON public.search_documents REFERENCING NEW TABLE AS new_rows FOR EACH STATEMENT EXECUTE FUNCTION public.enqueue_dependent_record_search();

CREATE TRIGGER search_documents_enqueue_dependents_update AFTER UPDATE ON public.search_documents REFERENCING OLD TABLE AS old_rows NEW TABLE AS new_rows FOR EACH STATEMENT EXECUTE FUNCTION public.enqueue_dependent_record_search();

CREATE TRIGGER starboard_entries_enqueue_discord_sync AFTER INSERT OR DELETE OR UPDATE OF score ON public.starboard_entries FOR EACH ROW EXECUTE FUNCTION public.enqueue_starboard_sync();

CREATE TRIGGER starboards_enqueue_discord_sync AFTER UPDATE ON public.starboards FOR EACH ROW EXECUTE FUNCTION public.enqueue_starboard_sync();

CREATE TRIGGER submission_decision_history AFTER INSERT ON public.build_edit_history FOR EACH ROW EXECUTE FUNCTION public.record_submission_decision();

CREATE TRIGGER submission_decision_vote AFTER UPDATE OF result ON public.vote_sessions FOR EACH ROW EXECUTE FUNCTION public.record_submission_decision();

CREATE TRIGGER submission_drafts_enqueue_status AFTER INSERT OR DELETE OR UPDATE ON public.submission_drafts FOR EACH ROW EXECUTE FUNCTION public.enqueue_submission_status();

CREATE TRIGGER submission_drafts_work_activity AFTER UPDATE OF preparation_retry_at, preparation_attempt ON public.submission_drafts FOR EACH ROW WHEN (((old.preparation_retry_at IS NOT NULL) OR (new.preparation_retry_at IS NOT NULL))) EXECUTE FUNCTION public.record_work_activity('preparation', 'id');

CREATE TRIGGER submission_finalization_inputs_immutable BEFORE UPDATE ON public.submission_finalization_inputs FOR EACH ROW EXECUTE FUNCTION public.reject_submission_finalization_input_update();

CREATE TRIGGER submission_finalization_jobs_notify_worker AFTER INSERT ON public.submission_finalization_jobs FOR EACH STATEMENT EXECUTE FUNCTION public.notify_worker_jobs();

CREATE TRIGGER submission_finalization_jobs_work_activity AFTER INSERT OR DELETE OR UPDATE ON public.submission_finalization_jobs FOR EACH ROW EXECUTE FUNCTION public.record_work_activity('queue', 'id');

CREATE TRIGGER submission_inference_runs_work_activity AFTER INSERT OR DELETE OR UPDATE ON public.submission_inference_runs FOR EACH ROW EXECUTE FUNCTION public.record_work_activity('queue', 'id');

CREATE TRIGGER submission_intake_enqueue_status AFTER INSERT OR DELETE OR UPDATE ON public.submission_supplied_attachments FOR EACH ROW EXECUTE FUNCTION public.enqueue_submission_status();

CREATE TRIGGER submission_runs_enqueue_status AFTER INSERT OR DELETE OR UPDATE ON public.submission_inference_runs FOR EACH ROW EXECUTE FUNCTION public.enqueue_submission_status();

CREATE TRIGGER tag_aliases_enqueue_search AFTER INSERT OR DELETE OR UPDATE ON public.tag_aliases FOR EACH ROW EXECUTE FUNCTION public.enqueue_metadata_search_projection();

CREATE TRIGGER tag_definitions_enqueue_records_delete AFTER DELETE ON public.tag_definitions FOR EACH ROW WHEN (((old.authority = 'official'::text) AND (old.semantic_kind <> 'showcase'::text))) EXECUTE FUNCTION public.enqueue_record_tag_change();

CREATE TRIGGER tag_definitions_enqueue_records_insert AFTER INSERT ON public.tag_definitions FOR EACH ROW WHEN (((new.authority = 'official'::text) AND (new.semantic_kind <> 'showcase'::text))) EXECUTE FUNCTION public.enqueue_record_tag_change();

CREATE TRIGGER tag_definitions_enqueue_records_update AFTER UPDATE ON public.tag_definitions FOR EACH ROW WHEN ((((old.authority = 'official'::text) AND (old.semantic_kind <> 'showcase'::text)) OR ((new.authority = 'official'::text) AND (new.semantic_kind <> 'showcase'::text)))) EXECUTE FUNCTION public.enqueue_record_tag_change();

CREATE TRIGGER tag_definitions_enqueue_search AFTER INSERT OR DELETE OR UPDATE ON public.tag_definitions FOR EACH ROW EXECUTE FUNCTION public.enqueue_metadata_search_projection();

CREATE TRIGGER tag_definitions_reserve_slug BEFORE INSERT OR UPDATE OF slug ON public.tag_definitions FOR EACH ROW EXECUTE FUNCTION public.reserve_tag_slug();

CREATE TRIGGER tag_translations_refresh AFTER INSERT OR DELETE OR UPDATE ON public.tag_translations FOR EACH ROW EXECUTE FUNCTION public.refresh_tag_translation();

CREATE TRIGGER tag_units_enqueue_records AFTER INSERT OR DELETE OR UPDATE ON public.tag_units FOR EACH STATEMENT EXECUTE FUNCTION public.enqueue_record_tag_change();

CREATE TRIGGER touch_record_listing_revision AFTER INSERT OR DELETE OR UPDATE OR TRUNCATE ON public.record_categories FOR EACH STATEMENT EXECUTE FUNCTION public.touch_record_listing_revision();

CREATE TRIGGER touch_record_listing_revision AFTER INSERT OR DELETE OR UPDATE OR TRUNCATE ON public.record_timeline_current FOR EACH STATEMENT EXECUTE FUNCTION public.touch_record_listing_revision();

CREATE TRIGGER touch_record_listing_revision AFTER INSERT OR DELETE OR UPDATE OR TRUNCATE ON public.record_version_aliases FOR EACH STATEMENT EXECUTE FUNCTION public.touch_record_listing_revision();

CREATE TRIGGER touch_record_listing_revision AFTER INSERT OR DELETE OR UPDATE OR TRUNCATE ON public.versions FOR EACH STATEMENT EXECUTE FUNCTION public.touch_record_listing_revision();

CREATE TRIGGER utilities_capture_edit BEFORE INSERT OR DELETE OR UPDATE ON public.utilities FOR EACH ROW EXECUTE FUNCTION public.capture_build_edit_trigger();

CREATE CONSTRAINT TRIGGER utilities_category_subtype_check AFTER INSERT OR DELETE OR UPDATE OF build_id ON public.utilities DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.enforce_build_category_subtype();

CREATE TRIGGER utilities_reject_truncate BEFORE TRUNCATE ON public.utilities FOR EACH STATEMENT EXECUTE FUNCTION public.capture_build_edit_trigger();

CREATE TRIGGER versions_capture_edit BEFORE INSERT OR DELETE OR UPDATE ON public.versions FOR EACH ROW EXECUTE FUNCTION public.capture_build_edit_trigger();

CREATE TRIGGER versions_enqueue_search AFTER INSERT OR DELETE OR UPDATE ON public.versions FOR EACH ROW EXECUTE FUNCTION public.enqueue_metadata_search_projection();

CREATE TRIGGER versions_reject_truncate BEFORE TRUNCATE ON public.versions FOR EACH STATEMENT EXECUTE FUNCTION public.capture_build_edit_trigger();

CREATE TRIGGER vote_sessions_emit_domain_event AFTER UPDATE OF status ON public.vote_sessions FOR EACH ROW EXECUTE FUNCTION public.emit_domain_event();

CREATE TRIGGER vote_sessions_enqueue_discord_sync AFTER INSERT OR DELETE OR UPDATE ON public.vote_sessions FOR EACH ROW EXECUTE FUNCTION public.enqueue_vote_session_sync();

CREATE CONSTRAINT TRIGGER vote_sessions_kind_subtype_check AFTER INSERT OR DELETE OR UPDATE ON public.vote_sessions DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.enforce_vote_session_kind_subtype();

CREATE TRIGGER votes_enqueue_discord_sync AFTER INSERT OR DELETE OR UPDATE ON public.votes FOR EACH ROW EXECUTE FUNCTION public.enqueue_vote_session_sync();

ALTER TABLE ONLY public.account_identities
    ADD CONSTRAINT account_identities_account_id_fkey FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.account_merge_tickets
    ADD CONSTRAINT account_merge_tickets_account_id_fkey FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.account_merge_tickets
    ADD CONSTRAINT account_merge_tickets_offered_to_account_id_fkey FOREIGN KEY (offered_to_account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.account_profiles
    ADD CONSTRAINT account_profiles_account_id_fkey FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.account_profiles
    ADD CONSTRAINT account_profiles_avatar_identity_id_fkey FOREIGN KEY (avatar_identity_id) REFERENCES public.account_identities(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.api_keys
    ADD CONSTRAINT api_keys_created_by_account_id_fkey FOREIGN KEY (created_by_account_id) REFERENCES public.accounts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.api_keys
    ADD CONSTRAINT api_keys_owner_account_id_fkey FOREIGN KEY (owner_account_id) REFERENCES public.accounts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.build_compatible_versions
    ADD CONSTRAINT build_compatible_versions_basis_version_id_fkey FOREIGN KEY (basis_version_id) REFERENCES public.versions(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.build_compatible_versions
    ADD CONSTRAINT build_compatible_versions_build_id_fkey FOREIGN KEY (build_id) REFERENCES public.builds(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.build_compatible_versions
    ADD CONSTRAINT build_compatible_versions_report_id_fkey FOREIGN KEY (report_id) REFERENCES public.build_version_reports(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.build_compatible_versions
    ADD CONSTRAINT build_compatible_versions_version_id_fkey FOREIGN KEY (version_id) REFERENCES public.versions(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.build_credits
    ADD CONSTRAINT build_credits_account_id_fkey FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.build_credits
    ADD CONSTRAINT build_credits_alias_id_fkey FOREIGN KEY (alias_id) REFERENCES public.creator_aliases(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.build_credits
    ADD CONSTRAINT build_credits_build_id_fkey FOREIGN KEY (build_id) REFERENCES public.builds(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.build_credits
    ADD CONSTRAINT build_credits_proposed_account_id_fkey FOREIGN KEY (proposed_account_id) REFERENCES public.accounts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.build_credits
    ADD CONSTRAINT build_credits_source_message_id_fkey FOREIGN KEY (source_message_id) REFERENCES public.messages(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.build_favourites
    ADD CONSTRAINT build_favourites_account_id_fkey FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.build_favourites
    ADD CONSTRAINT build_favourites_build_id_fkey FOREIGN KEY (build_id) REFERENCES public.builds(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.build_edit_history
    ADD CONSTRAINT build_history_after_fkey FOREIGN KEY (build_id, after_state_id) REFERENCES public.build_history_states(build_id, id);

ALTER TABLE ONLY public.build_edit_history
    ADD CONSTRAINT build_history_before_fkey FOREIGN KEY (build_id, before_state_id) REFERENCES public.build_history_states(build_id, id);

ALTER TABLE ONLY public.build_image_mirrors
    ADD CONSTRAINT build_image_mirrors_build_id_url_fkey FOREIGN KEY (build_id, url) REFERENCES public.build_links(build_id, url) ON DELETE CASCADE;

ALTER TABLE ONLY public.build_lineage_confirmations
    ADD CONSTRAINT build_lineage_confirmations_account_id_fkey FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.build_lineage_confirmations
    ADD CONSTRAINT build_lineage_confirmations_build_id_fkey FOREIGN KEY (build_id) REFERENCES public.builds(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.build_links
    ADD CONSTRAINT build_links_build_id_fkey FOREIGN KEY (build_id) REFERENCES public.builds(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.build_schematics
    ADD CONSTRAINT build_schematics_build_id_fkey FOREIGN KEY (build_id) REFERENCES public.builds(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.build_schematics
    ADD CONSTRAINT build_schematics_file_sha256_fkey FOREIGN KEY (file_sha256) REFERENCES public.schematic_files(sha256) ON DELETE RESTRICT;

ALTER TABLE ONLY public.build_schematics
    ADD CONSTRAINT build_schematics_rights_attested_by_account_id_fkey FOREIGN KEY (rights_attested_by_account_id) REFERENCES public.accounts(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.build_schematics
    ADD CONSTRAINT build_schematics_uploaded_by_account_id_fkey FOREIGN KEY (uploaded_by_account_id) REFERENCES public.accounts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.build_source_messages
    ADD CONSTRAINT build_source_messages_build_id_fkey FOREIGN KEY (build_id) REFERENCES public.builds(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.build_source_messages
    ADD CONSTRAINT build_source_messages_message_id_fkey FOREIGN KEY (message_id) REFERENCES public.messages(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.build_submissions
    ADD CONSTRAINT build_submissions_submitter_account_id_fkey FOREIGN KEY (submitter_account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.build_tag_assignments
    ADD CONSTRAINT build_tag_assignments_build_id_fkey FOREIGN KEY (build_id) REFERENCES public.builds(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.build_tag_assignments
    ADD CONSTRAINT build_tag_assignments_created_by_account_id_fkey FOREIGN KEY (created_by_account_id) REFERENCES public.accounts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.build_tag_assignments
    ADD CONSTRAINT build_tag_assignments_definition_value_fkey FOREIGN KEY (tag_id, value_type) REFERENCES public.tag_definitions(id, value_type) ON DELETE RESTRICT;

ALTER TABLE ONLY public.build_tag_assignments
    ADD CONSTRAINT build_tag_assignments_display_unit_fkey FOREIGN KEY (display_unit_key) REFERENCES public.tag_units(key) ON DELETE RESTRICT;

ALTER TABLE ONLY public.build_version_reports
    ADD CONSTRAINT build_version_reports_account_id_fkey FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.build_version_reports
    ADD CONSTRAINT build_version_reports_build_id_fkey FOREIGN KEY (build_id) REFERENCES public.builds(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.build_version_reports
    ADD CONSTRAINT build_version_reports_reviewer_id_fkey FOREIGN KEY (reviewer_id) REFERENCES public.accounts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.build_version_reports
    ADD CONSTRAINT build_version_reports_version_id_fkey FOREIGN KEY (version_id) REFERENCES public.versions(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.build_versions
    ADD CONSTRAINT build_versions_build_id_fkey FOREIGN KEY (build_id) REFERENCES public.builds(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.build_versions
    ADD CONSTRAINT build_versions_version_id_fkey FOREIGN KEY (version_id) REFERENCES public.versions(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.build_vote_sessions
    ADD CONSTRAINT build_vote_sessions_build_id_fkey FOREIGN KEY (build_id) REFERENCES public.builds(id) ON UPDATE CASCADE ON DELETE CASCADE;

ALTER TABLE ONLY public.build_vote_sessions
    ADD CONSTRAINT build_vote_sessions_vote_session_id_fkey FOREIGN KEY (vote_session_id) REFERENCES public.vote_sessions(id) ON UPDATE CASCADE ON DELETE CASCADE;

ALTER TABLE ONLY public.builds
    ADD CONSTRAINT builds_predecessor_id_fkey FOREIGN KEY (predecessor_id) REFERENCES public.builds(id);

ALTER TABLE ONLY public.builds
    ADD CONSTRAINT builds_submitter_account_id_fkey FOREIGN KEY (submitter_account_id) REFERENCES public.accounts(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.catalogue_preferences
    ADD CONSTRAINT catalogue_preferences_account_id_fkey FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.catalogue_reports
    ADD CONSTRAINT catalogue_reports_build_id_fkey FOREIGN KEY (build_id) REFERENCES public.builds(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.catalogue_reports
    ADD CONSTRAINT catalogue_reports_record_id_fkey FOREIGN KEY (record_id) REFERENCES public.record_timeline_titles(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.catalogue_reports
    ADD CONSTRAINT catalogue_reports_reporter_id_fkey FOREIGN KEY (reporter_id) REFERENCES public.accounts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.catalogue_reports
    ADD CONSTRAINT catalogue_reports_reviewer_id_fkey FOREIGN KEY (reviewer_id) REFERENCES public.accounts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.cli_device_enrollments
    ADD CONSTRAINT cli_device_enrollments_approved_account_id_fkey FOREIGN KEY (approved_by_account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.cli_devices
    ADD CONSTRAINT cli_devices_account_id_fkey FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.cli_session_challenges
    ADD CONSTRAINT cli_session_challenges_device_id_fkey FOREIGN KEY (device_id) REFERENCES public.cli_devices(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.cli_sessions
    ADD CONSTRAINT cli_sessions_device_id_fkey FOREIGN KEY (device_id) REFERENCES public.cli_devices(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.collection_entries
    ADD CONSTRAINT collection_entries_build_id_fkey FOREIGN KEY (build_id) REFERENCES public.builds(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.collection_entries
    ADD CONSTRAINT collection_entries_collection_id_fkey FOREIGN KEY (collection_id) REFERENCES public.collections(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.collection_entries
    ADD CONSTRAINT collection_entries_creator_id_fkey FOREIGN KEY (creator_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.collection_entries
    ADD CONSTRAINT collection_entries_record_id_fkey FOREIGN KEY (record_id) REFERENCES public.record_timeline_titles(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.collection_entries
    ADD CONSTRAINT collection_entries_tag_id_fkey FOREIGN KEY (tag_id) REFERENCES public.tag_definitions(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.collections
    ADD CONSTRAINT collections_owner_account_id_fkey FOREIGN KEY (owner_account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.conversation_deliveries
    ADD CONSTRAINT conversation_deliveries_entry_id_fkey FOREIGN KEY (entry_id) REFERENCES public.conversation_entries(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.conversation_entries
    ADD CONSTRAINT conversation_entries_author_account_id_fkey FOREIGN KEY (author_account_id) REFERENCES public.accounts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.conversation_entries
    ADD CONSTRAINT conversation_entries_conversation_id_fkey FOREIGN KEY (conversation_id) REFERENCES public.conversations(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.conversation_threads
    ADD CONSTRAINT conversation_threads_conversation_id_fkey FOREIGN KEY (conversation_id) REFERENCES public.conversations(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.conversations
    ADD CONSTRAINT conversations_build_id_fkey FOREIGN KEY (build_id) REFERENCES public.builds(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.conversations
    ADD CONSTRAINT conversations_edit_submission_id_fkey FOREIGN KEY (edit_submission_id) REFERENCES public.build_submissions(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.creator_alias_claims
    ADD CONSTRAINT creator_alias_claims_account_id_fkey FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.creator_alias_claims
    ADD CONSTRAINT creator_alias_claims_alias_id_fkey FOREIGN KEY (alias_id) REFERENCES public.creator_aliases(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.creator_alias_claims
    ADD CONSTRAINT creator_alias_claims_resolved_by_account_id_fkey FOREIGN KEY (resolved_by_account_id) REFERENCES public.accounts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.delete_log_vote_sessions
    ADD CONSTRAINT delete_log_vote_sessions_vote_session_id_fkey FOREIGN KEY (vote_session_id) REFERENCES public.vote_sessions(id) ON UPDATE CASCADE ON DELETE CASCADE;

ALTER TABLE ONLY public.discord_posts
    ADD CONSTRAINT discord_posts_message_id_fkey FOREIGN KEY (message_id) REFERENCES public.messages(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.domain_event_deliveries
    ADD CONSTRAINT domain_event_deliveries_consumer_fkey FOREIGN KEY (consumer) REFERENCES public.domain_event_consumers(name) ON DELETE CASCADE;

ALTER TABLE ONLY public.domain_event_deliveries
    ADD CONSTRAINT domain_event_deliveries_event_id_fkey FOREIGN KEY (event_id) REFERENCES public.domain_events(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.door_range_recompute_queue
    ADD CONSTRAINT door_range_recompute_queue_query_id_fkey FOREIGN KEY (query_id) REFERENCES public.door_range_registrations(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.door_range_runs
    ADD CONSTRAINT door_range_runs_query_id_fkey FOREIGN KEY (query_id) REFERENCES public.door_range_registrations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.door_range_runs
    ADD CONSTRAINT door_range_runs_rules_revision_id_fkey FOREIGN KEY (rules_revision_id) REFERENCES public.rules_revisions(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.door_range_snapshots
    ADD CONSTRAINT door_range_snapshots_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.door_range_runs(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.door_region_attempts
    ADD CONSTRAINT door_region_attempts_query_id_fkey FOREIGN KEY (query_id) REFERENCES public.door_region_queries(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.door_region_attempts
    ADD CONSTRAINT door_region_attempts_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.record_computation_runs(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.door_region_attempts
    ADD CONSTRAINT door_region_attempts_snapshot_digest_fkey FOREIGN KEY (snapshot_digest) REFERENCES public.door_region_snapshots(digest) ON DELETE RESTRICT;

ALTER TABLE ONLY public.door_region_queries
    ADD CONSTRAINT door_region_queries_latest_run_id_fkey FOREIGN KEY (latest_run_id) REFERENCES public.record_computation_runs(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.door_region_queries
    ADD CONSTRAINT door_region_queries_published_run_id_fkey FOREIGN KEY (published_run_id) REFERENCES public.record_computation_runs(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.door_span_holders
    ADD CONSTRAINT door_span_holders_record_id_fkey FOREIGN KEY (record_id) REFERENCES public.door_span_records(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.door_span_records
    ADD CONSTRAINT door_span_records_query_id_fkey FOREIGN KEY (query_id) REFERENCES public.door_region_queries(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.doors
    ADD CONSTRAINT doors_build_id_fkey FOREIGN KEY (build_id) REFERENCES public.entrances(build_id) ON DELETE CASCADE;

ALTER TABLE ONLY public.entrances
    ADD CONSTRAINT entrances_build_id_fkey FOREIGN KEY (build_id) REFERENCES public.builds(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.extenders
    ADD CONSTRAINT extenders_build_id_fkey FOREIGN KEY (build_id) REFERENCES public.builds(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.generic_vote_role_weights
    ADD CONSTRAINT generic_vote_role_weights_vote_session_id_fkey FOREIGN KEY (vote_session_id) REFERENCES public.generic_vote_sessions(vote_session_id) ON DELETE CASCADE;

ALTER TABLE ONLY public.generic_vote_sessions
    ADD CONSTRAINT generic_vote_sessions_guild_id_fkey FOREIGN KEY (guild_id) REFERENCES public.server_settings(server_id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.generic_vote_sessions
    ADD CONSTRAINT generic_vote_sessions_vote_session_id_fkey FOREIGN KEY (vote_session_id) REFERENCES public.vote_sessions(id) ON UPDATE CASCADE ON DELETE CASCADE;

ALTER TABLE ONLY public.guild_vote_emojis
    ADD CONSTRAINT guild_vote_emojis_guild_id_fkey FOREIGN KEY (guild_id) REFERENCES public.server_settings(server_id) ON DELETE CASCADE;

ALTER TABLE ONLY public.guild_vote_role_weights
    ADD CONSTRAINT guild_vote_role_weights_guild_id_fkey FOREIGN KEY (guild_id) REFERENCES public.server_settings(server_id) ON DELETE CASCADE;

ALTER TABLE ONLY public.impersonated_edits
    ADD CONSTRAINT impersonated_edits_use_id_fkey FOREIGN KEY (use_id) REFERENCES public.impersonation_uses(id);

ALTER TABLE ONLY public.impersonation_uses
    ADD CONSTRAINT impersonation_uses_session_id_fkey FOREIGN KEY (session_id) REFERENCES public.impersonation_sessions(id);

ALTER TABLE ONLY public.media_artifact_publications
    ADD CONSTRAINT media_artifact_publications_object_key_fkey FOREIGN KEY (object_key) REFERENCES public.media_artifact_objects(object_key) ON DELETE CASCADE;

ALTER TABLE ONLY public.media_artifacts
    ADD CONSTRAINT media_artifacts_object_key_fkey FOREIGN KEY (object_key) REFERENCES public.media_artifact_objects(object_key);

ALTER TABLE ONLY public.media_artifacts
    ADD CONSTRAINT media_artifacts_upload_id_fkey FOREIGN KEY (upload_id) REFERENCES public.media_uploads(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.media_draft_references
    ADD CONSTRAINT media_draft_references_draft_id_fkey FOREIGN KEY (draft_id) REFERENCES public.submission_drafts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.media_draft_references
    ADD CONSTRAINT media_draft_references_upload_id_fkey FOREIGN KEY (upload_id) REFERENCES public.media_uploads(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.media_normalization_jobs
    ADD CONSTRAINT media_normalization_jobs_upload_id_fkey FOREIGN KEY (upload_id) REFERENCES public.media_uploads(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.minecraft_paper_installations
    ADD CONSTRAINT minecraft_paper_installations_owner_account_id_fkey FOREIGN KEY (owner_account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.minecraft_player_challenges
    ADD CONSTRAINT minecraft_player_challenges_approved_account_id_fkey FOREIGN KEY (approved_by_account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.minecraft_player_challenges
    ADD CONSTRAINT minecraft_player_challenges_installation_id_fkey FOREIGN KEY (installation_id) REFERENCES public.minecraft_paper_installations(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.minecraft_player_grants
    ADD CONSTRAINT minecraft_player_grants_account_id_fkey FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.minecraft_player_grants
    ADD CONSTRAINT minecraft_player_grants_challenge_id_fkey FOREIGN KEY (challenge_id) REFERENCES public.minecraft_player_challenges(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.minecraft_player_grants
    ADD CONSTRAINT minecraft_player_grants_installation_id_fkey FOREIGN KEY (installation_id) REFERENCES public.minecraft_paper_installations(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.notification_deliveries
    ADD CONSTRAINT notification_deliveries_account_id_fkey FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.notification_deliveries
    ADD CONSTRAINT notification_deliveries_notification_owner_fkey FOREIGN KEY (notification_id, account_id) REFERENCES public.notifications(id, account_id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED;

ALTER TABLE ONLY public.notification_profiles
    ADD CONSTRAINT notification_profiles_account_id_fkey FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.notification_subscriptions
    ADD CONSTRAINT notification_subscriptions_account_id_fkey FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.notification_subscriptions
    ADD CONSTRAINT notification_subscriptions_record_id_fkey FOREIGN KEY (record_id) REFERENCES public.record_timeline_titles(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.notifications
    ADD CONSTRAINT notifications_account_id_fkey FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.notifications
    ADD CONSTRAINT notifications_event_id_fkey FOREIGN KEY (event_id) REFERENCES public.domain_events(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.other_builds
    ADD CONSTRAINT other_builds_build_id_fkey FOREIGN KEY (build_id) REFERENCES public.builds(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.permission_audit_log
    ADD CONSTRAINT permission_audit_log_actor_fkey FOREIGN KEY (actor_account_id) REFERENCES public.accounts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.permission_grants
    ADD CONSTRAINT permission_grants_granted_by_fkey FOREIGN KEY (granted_by_account_id) REFERENCES public.accounts(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.permission_grants
    ADD CONSTRAINT permission_grants_subject_account_fkey FOREIGN KEY (subject_account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.permission_role_assignments
    ADD CONSTRAINT permission_role_assignments_granted_by_fkey FOREIGN KEY (granted_by_account_id) REFERENCES public.accounts(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.permission_role_assignments
    ADD CONSTRAINT permission_role_assignments_role_id_fkey FOREIGN KEY (role_id) REFERENCES public.permission_roles(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.permission_role_assignments
    ADD CONSTRAINT permission_role_assignments_subject_account_fkey FOREIGN KEY (subject_account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.permission_role_includes
    ADD CONSTRAINT permission_role_includes_added_by_fkey FOREIGN KEY (added_by_account_id) REFERENCES public.accounts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.permission_role_includes
    ADD CONSTRAINT permission_role_includes_included_role_id_fkey FOREIGN KEY (included_role_id) REFERENCES public.permission_roles(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.permission_role_includes
    ADD CONSTRAINT permission_role_includes_role_id_fkey FOREIGN KEY (role_id) REFERENCES public.permission_roles(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.permission_role_patterns
    ADD CONSTRAINT permission_role_patterns_added_by_fkey FOREIGN KEY (added_by_account_id) REFERENCES public.accounts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.permission_role_patterns
    ADD CONSTRAINT permission_role_patterns_role_id_fkey FOREIGN KEY (role_id) REFERENCES public.permission_roles(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.permission_roles
    ADD CONSTRAINT permission_roles_created_by_fkey FOREIGN KEY (created_by_account_id) REFERENCES public.accounts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.public_account_redirects
    ADD CONSTRAINT public_account_redirects_target_account_id_fkey FOREIGN KEY (target_account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.messages
    ADD CONSTRAINT public_messages_server_id_fkey FOREIGN KEY (guild_id) REFERENCES public.server_settings(server_id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.record_category_memberships
    ADD CONSTRAINT record_category_memberships_category_id_fkey FOREIGN KEY (category_id) REFERENCES public.record_categories(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.record_category_memberships
    ADD CONSTRAINT record_category_memberships_version_id_fkey FOREIGN KEY (version_id) REFERENCES public.versions(id);

ALTER TABLE ONLY public.record_computation_runs
    ADD CONSTRAINT record_computation_runs_rules_revision_id_fkey FOREIGN KEY (rules_revision_id) REFERENCES public.rules_revisions(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.record_drift
    ADD CONSTRAINT record_drift_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.record_computation_runs(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.record_drift
    ADD CONSTRAINT record_drift_title_id_fkey FOREIGN KEY (title_id) REFERENCES public.record_timeline_titles(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.record_drift
    ADD CONSTRAINT record_drift_version_id_fkey FOREIGN KEY (version_id) REFERENCES public.versions(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.record_headlines
    ADD CONSTRAINT record_headlines_title_id_fkey FOREIGN KEY (title_id) REFERENCES public.record_timeline_titles(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.record_recompute_queue
    ADD CONSTRAINT record_recompute_queue_title_id_fkey FOREIGN KEY (title_id) REFERENCES public.record_timeline_titles(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.record_timeline_current
    ADD CONSTRAINT record_timeline_current_category_id_fkey FOREIGN KEY (category_id) REFERENCES public.record_categories(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.record_timeline_current
    ADD CONSTRAINT record_timeline_current_outcome_id_fkey FOREIGN KEY (outcome_id) REFERENCES public.record_timeline_outcomes(id);

ALTER TABLE ONLY public.record_timeline_current
    ADD CONSTRAINT record_timeline_current_title_id_fkey FOREIGN KEY (title_id) REFERENCES public.record_timeline_titles(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.record_timeline_outcome_builds
    ADD CONSTRAINT record_timeline_outcome_builds_outcome_id_fkey FOREIGN KEY (outcome_id) REFERENCES public.record_timeline_outcomes(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.record_timeline_periods
    ADD CONSTRAINT record_timeline_periods_outcome_id_fkey FOREIGN KEY (outcome_id) REFERENCES public.record_timeline_outcomes(id);

ALTER TABLE ONLY public.record_timeline_periods
    ADD CONSTRAINT record_timeline_periods_title_id_fkey FOREIGN KEY (title_id) REFERENCES public.record_timeline_titles(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.record_timeline_publications
    ADD CONSTRAINT record_timeline_publications_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.record_computation_runs(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.record_timeline_publications
    ADD CONSTRAINT record_timeline_publications_title_id_fkey FOREIGN KEY (title_id) REFERENCES public.record_timeline_titles(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.record_timeline_published_outcomes
    ADD CONSTRAINT record_timeline_published_outcomes_outcome_id_fkey FOREIGN KEY (outcome_id) REFERENCES public.record_timeline_outcomes(id);

ALTER TABLE ONLY public.record_timeline_published_outcomes
    ADD CONSTRAINT record_timeline_published_outcomes_publication_id_fkey FOREIGN KEY (publication_id) REFERENCES public.record_timeline_publications(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.record_timeline_titles
    ADD CONSTRAINT record_timeline_titles_category_id_fkey FOREIGN KEY (category_id) REFERENCES public.record_categories(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.record_version_aliases
    ADD CONSTRAINT record_version_aliases_version_fkey FOREIGN KEY (edition, version_id) REFERENCES public.versions(edition, id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.retained_media_previews
    ADD CONSTRAINT retained_media_previews_artifact_id_fkey FOREIGN KEY (artifact_id) REFERENCES public.media_artifacts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.runtime_setting_changes
    ADD CONSTRAINT runtime_setting_changes_actor_account_id_fkey FOREIGN KEY (actor_account_id) REFERENCES public.accounts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.saved_filters
    ADD CONSTRAINT saved_filters_account_id_fkey FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.schematic_render_queue
    ADD CONSTRAINT schematic_render_queue_build_id_fkey FOREIGN KEY (build_id) REFERENCES public.builds(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.schematic_renders
    ADD CONSTRAINT schematic_renders_build_schematic_id_fkey FOREIGN KEY (build_schematic_id) REFERENCES public.build_schematics(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.schematic_renders
    ADD CONSTRAINT schematic_renders_object_key_fkey FOREIGN KEY (object_key) REFERENCES public.schematic_preview_objects(object_key) ON DELETE RESTRICT;

ALTER TABLE ONLY public.search_embedding_queue
    ADD CONSTRAINT search_embedding_queue_document_id_fkey FOREIGN KEY (document_id) REFERENCES public.search_documents(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.search_values
    ADD CONSTRAINT search_values_document_id_fkey FOREIGN KEY (document_id) REFERENCES public.search_documents(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.starboard_emojis
    ADD CONSTRAINT starboard_emojis_starboard_id_fkey FOREIGN KEY (starboard_id) REFERENCES public.starboards(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.starboard_entries
    ADD CONSTRAINT starboard_entries_origin_message_id_fkey FOREIGN KEY (origin_message_id) REFERENCES public.starboard_origin_messages(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.starboard_entries
    ADD CONSTRAINT starboard_entries_starboard_id_fkey FOREIGN KEY (starboard_id) REFERENCES public.starboards(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.starboard_origin_messages
    ADD CONSTRAINT starboard_origin_messages_id_fkey FOREIGN KEY (id) REFERENCES public.messages(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.starboard_role_multipliers
    ADD CONSTRAINT starboard_role_multipliers_starboard_id_fkey FOREIGN KEY (starboard_id) REFERENCES public.starboards(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.starboard_sources
    ADD CONSTRAINT starboard_sources_guild_id_fkey FOREIGN KEY (guild_id) REFERENCES public.server_settings(server_id) ON DELETE CASCADE;

ALTER TABLE ONLY public.starboard_sources
    ADD CONSTRAINT starboard_sources_starboard_id_fkey FOREIGN KEY (starboard_id) REFERENCES public.starboards(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.starboard_votes
    ADD CONSTRAINT starboard_votes_origin_message_id_fkey FOREIGN KEY (origin_message_id) REFERENCES public.starboard_origin_messages(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.starboard_votes
    ADD CONSTRAINT starboard_votes_starboard_id_fkey FOREIGN KEY (starboard_id) REFERENCES public.starboards(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.starboards
    ADD CONSTRAINT starboards_guild_id_fkey FOREIGN KEY (guild_id) REFERENCES public.server_settings(server_id) ON DELETE CASCADE;

ALTER TABLE ONLY public.submission_draft_changes
    ADD CONSTRAINT submission_draft_changes_actor_account_id_fkey FOREIGN KEY (actor_account_id) REFERENCES public.accounts(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.submission_draft_changes
    ADD CONSTRAINT submission_draft_changes_draft_id_fkey FOREIGN KEY (draft_id) REFERENCES public.submission_drafts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.submission_draft_editors
    ADD CONSTRAINT submission_draft_editors_account_id_fkey FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.submission_draft_editors
    ADD CONSTRAINT submission_draft_editors_draft_id_fkey FOREIGN KEY (draft_id) REFERENCES public.submission_drafts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.submission_draft_schematics
    ADD CONSTRAINT submission_draft_schematics_draft_id_fkey FOREIGN KEY (draft_id) REFERENCES public.submission_drafts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.submission_draft_schematics
    ADD CONSTRAINT submission_draft_schematics_source_id_fkey FOREIGN KEY (source_id) REFERENCES public.submission_schematic_sources(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.submission_drafts
    ADD CONSTRAINT submission_drafts_owner_account_id_fkey FOREIGN KEY (owner_account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.submission_drafts
    ADD CONSTRAINT submission_drafts_predecessor_id_fkey FOREIGN KEY (predecessor_id) REFERENCES public.builds(id);

ALTER TABLE ONLY public.submission_drafts
    ADD CONSTRAINT submission_drafts_submission_actor_account_id_fkey FOREIGN KEY (submission_actor_account_id) REFERENCES public.accounts(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.submission_finalization_inputs
    ADD CONSTRAINT submission_finalization_inputs_job_id_fkey FOREIGN KEY (job_id) REFERENCES public.submission_finalization_jobs(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.submission_finalization_jobs
    ADD CONSTRAINT submission_finalization_jobs_draft_id_fkey FOREIGN KEY (draft_id) REFERENCES public.submission_drafts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.submission_finalization_jobs
    ADD CONSTRAINT submission_finalization_jobs_requested_by_account_id_fkey FOREIGN KEY (requested_by_account_id) REFERENCES public.accounts(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.submission_finalization_results
    ADD CONSTRAINT submission_finalization_results_job_id_fkey FOREIGN KEY (job_id) REFERENCES public.submission_finalization_jobs(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.submission_inference_runs
    ADD CONSTRAINT submission_inference_runs_owner_account_id_fkey FOREIGN KEY (owner_account_id) REFERENCES public.accounts(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.submission_receipt_media
    ADD CONSTRAINT submission_receipt_media_job_id_fkey FOREIGN KEY (job_id) REFERENCES public.submission_finalization_results(job_id) ON DELETE CASCADE;

ALTER TABLE ONLY public.submission_receipt_media
    ADD CONSTRAINT submission_receipt_media_upload_id_fkey FOREIGN KEY (upload_id) REFERENCES public.media_uploads(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.submission_revision_proposals
    ADD CONSTRAINT submission_revision_proposals_approved_by_account_id_fkey FOREIGN KEY (approved_by_account_id) REFERENCES public.accounts(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.submission_revision_proposals
    ADD CONSTRAINT submission_revision_proposals_build_id_fkey FOREIGN KEY (build_id) REFERENCES public.builds(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.submission_revision_proposals
    ADD CONSTRAINT submission_revision_proposals_owner_account_id_fkey FOREIGN KEY (owner_account_id) REFERENCES public.accounts(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.submission_revision_proposals
    ADD CONSTRAINT submission_revision_proposals_requested_by_account_id_fkey FOREIGN KEY (requested_by_account_id) REFERENCES public.accounts(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.submission_schematic_sources
    ADD CONSTRAINT submission_schematic_sources_owner_account_id_fkey FOREIGN KEY (owner_account_id) REFERENCES public.accounts(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.submission_schematic_sources
    ADD CONSTRAINT submission_schematic_sources_uploaded_by_account_id_fkey FOREIGN KEY (uploaded_by_account_id) REFERENCES public.accounts(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.submission_supplied_attachments
    ADD CONSTRAINT submission_supplied_attachments_draft_id_fkey FOREIGN KEY (draft_id) REFERENCES public.submission_drafts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.tag_aliases
    ADD CONSTRAINT tag_aliases_tag_id_fkey FOREIGN KEY (tag_id) REFERENCES public.tag_definitions(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.tag_applicabilities
    ADD CONSTRAINT tag_applicabilities_tag_id_fkey FOREIGN KEY (tag_id) REFERENCES public.tag_definitions(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.tag_definitions
    ADD CONSTRAINT tag_definitions_canonical_unit_fkey FOREIGN KEY (canonical_unit_key) REFERENCES public.tag_units(key) ON DELETE RESTRICT;

ALTER TABLE ONLY public.tag_definitions
    ADD CONSTRAINT tag_definitions_created_by_account_id_fkey FOREIGN KEY (created_by_account_id) REFERENCES public.accounts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.tag_definitions
    ADD CONSTRAINT tag_definitions_display_unit_fkey FOREIGN KEY (default_display_unit_key) REFERENCES public.tag_units(key) ON DELETE RESTRICT;

ALTER TABLE ONLY public.tag_definitions
    ADD CONSTRAINT tag_definitions_slug_owner_fkey FOREIGN KEY (slug, id) REFERENCES public.tag_slugs(slug, tag_id) DEFERRABLE INITIALLY DEFERRED;

ALTER TABLE ONLY public.tag_record_thresholds
    ADD CONSTRAINT tag_record_thresholds_definition_value_fkey FOREIGN KEY (tag_id, value_type) REFERENCES public.tag_definitions(id, value_type) ON DELETE CASCADE;

ALTER TABLE ONLY public.tag_relations
    ADD CONSTRAINT tag_relations_source_fkey FOREIGN KEY (source_tag_id) REFERENCES public.tag_definitions(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.tag_relations
    ADD CONSTRAINT tag_relations_target_fkey FOREIGN KEY (target_tag_id) REFERENCES public.tag_definitions(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.tag_review_actions
    ADD CONSTRAINT tag_review_actions_reviewer_id_fkey FOREIGN KEY (reviewer_id) REFERENCES public.accounts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.tag_review_actions
    ADD CONSTRAINT tag_review_actions_tag_id_fkey FOREIGN KEY (tag_id) REFERENCES public.tag_definitions(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.tag_slugs
    ADD CONSTRAINT tag_slugs_tag_id_fkey FOREIGN KEY (tag_id) REFERENCES public.tag_definitions(id) ON DELETE SET NULL DEFERRABLE INITIALLY DEFERRED;

ALTER TABLE ONLY public.tag_translations
    ADD CONSTRAINT tag_translations_tag_id_fkey FOREIGN KEY (tag_id) REFERENCES public.tag_definitions(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.title_definition_tags
    ADD CONSTRAINT title_definition_tags_definition_id_fkey FOREIGN KEY (definition_id) REFERENCES public.title_definitions(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.title_definition_tags
    ADD CONSTRAINT title_definition_tags_tag_id_fkey FOREIGN KEY (tag_id) REFERENCES public.tag_definitions(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.title_definitions
    ADD CONSTRAINT title_definitions_rules_revision_id_fkey FOREIGN KEY (rules_revision_id) REFERENCES public.rules_revisions(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.title_definitions
    ADD CONSTRAINT title_definitions_title_id_fkey FOREIGN KEY (title_id) REFERENCES public.record_timeline_titles(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.utilities
    ADD CONSTRAINT utilities_build_id_fkey FOREIGN KEY (build_id) REFERENCES public.builds(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.vote_ballot_events
    ADD CONSTRAINT vote_ballot_events_account_id_fkey FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.vote_ballot_events
    ADD CONSTRAINT vote_ballot_events_option_fkey FOREIGN KEY (vote_session_id, option_identifier) REFERENCES public.vote_session_options(vote_session_id, identifier) ON DELETE CASCADE;

ALTER TABLE ONLY public.vote_ballot_events
    ADD CONSTRAINT vote_ballot_events_vote_session_id_fkey FOREIGN KEY (vote_session_id) REFERENCES public.vote_sessions(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.vote_session_option_aliases
    ADD CONSTRAINT vote_session_option_aliases_option_fkey FOREIGN KEY (vote_session_id, option_identifier) REFERENCES public.vote_session_options(vote_session_id, identifier) ON UPDATE CASCADE ON DELETE CASCADE;

ALTER TABLE ONLY public.vote_session_options
    ADD CONSTRAINT vote_session_options_vote_session_id_fkey FOREIGN KEY (vote_session_id) REFERENCES public.vote_sessions(id) ON UPDATE CASCADE ON DELETE CASCADE;

ALTER TABLE ONLY public.vote_sessions
    ADD CONSTRAINT vote_sessions_author_account_id_fkey FOREIGN KEY (author_account_id) REFERENCES public.accounts(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.votes
    ADD CONSTRAINT votes_account_id_fkey FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.votes
    ADD CONSTRAINT votes_guild_id_fkey FOREIGN KEY (guild_id) REFERENCES public.server_settings(server_id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.votes
    ADD CONSTRAINT votes_option_fkey FOREIGN KEY (vote_session_id, option_identifier) REFERENCES public.vote_session_options(vote_session_id, identifier);

ALTER TABLE ONLY public.votes
    ADD CONSTRAINT votes_vote_session_id_fkey FOREIGN KEY (vote_session_id) REFERENCES public.vote_sessions(id) ON UPDATE CASCADE ON DELETE CASCADE;

ALTER TABLE ONLY public.web_sessions
    ADD CONSTRAINT web_sessions_account_id_fkey FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;
