"""Read the caller's account download from one read-only PostgreSQL snapshot."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Select, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from squid.core.actors import Actor
from squid.core.builds.domain import BuildStatus
from squid.core.builds.models import Build
from squid.core.creators.infrastructure.attribution import attributed_credits
from squid.core.exports import Download, ExportFormat, ExportTable, encode_export
from squid.core.persistence.unit_of_work import ExportSnapshots
from squid.core.submissions.models.reviews import BuildSubmission
from squid.core.unit_of_work import UnitOfWork


@dataclass(frozen=True)
class Section:
    name: str
    columns: dict[str, str]
    query: str | Select

    async def rows(self, session: AsyncSession, account_id: int) -> AsyncIterator[dict[str, object]]:
        result = await session.stream(
            text(self.query) if isinstance(self.query, str) else self.query,
            {"account": account_id},
            execution_options={"yield_per": 64},
        )
        try:
            async for row in result.mappings():
                values = {}
                for key, kind in self.columns.items():
                    value = row[key]
                    if value is not None and kind.rstrip("?") == "id":
                        value = str(value)
                    elif isinstance(value, datetime):
                        value = value.isoformat()
                    values[key] = value
                yield values
        finally:
            await result.close()


_DISCORD_IDS = "SELECT subject::bigint FROM account_identities WHERE provider = 'discord' AND account_id = :account"
"""The account's Discord IDs, for what the bot stores about Discord users whether or not they have an account."""

SECTIONS = (
    Section(
        "build_favourites",
        {"build_id": "id", "created_at": "timestamp"},
        "SELECT build_id, created_at FROM build_favourites WHERE account_id = :account ORDER BY created_at DESC, build_id DESC",
    ),
    Section(
        "saved_filters",
        {
            "id": "string",
            "listing": "string",
            "name": "string",
            "filter": "json",
            "is_default": "boolean",
            "created_at": "timestamp",
        },
        "SELECT id::text AS id, listing, name, filter, is_default, created_at FROM saved_filters "
        "WHERE account_id = :account ORDER BY listing, name",
    ),
    Section(
        "collections",
        {
            "id": "id",
            "title": "string",
            "description": "string?",
            "visibility": "string",
            "created_at": "timestamp",
            "updated_at": "timestamp",
        },
        "SELECT id, title, description, visibility, created_at, updated_at FROM collections WHERE owner_account_id = :account ORDER BY id",
    ),
    Section(
        "collection_entries",
        {
            "collection_id": "id",
            "id": "id",
            "position": "integer",
            "note": "string?",
            "build_id": "id?",
            "record_id": "id?",
            "tag_id": "id?",
            "creator_id": "id?",
        },
        "SELECT e.collection_id, e.id, e.position, e.note, e.build_id, e.record_id, e.tag_id, r.public_id AS creator_id "
        "FROM collection_entries e JOIN collections c ON c.id = e.collection_id LEFT JOIN creators r ON r.id = e.creator_id "
        "WHERE c.owner_account_id = :account ORDER BY e.collection_id, e.position",
    ),
    Section(
        "account",
        {
            "public_account_id": "id",
            "created_at": "timestamp",
            "discord_build_indexing_enabled": "boolean",
            "title_baseline": "integer[]?",
            "time_zone": "string?",
            "privacy_notice_version": "string?",
            "privacy_notice_acknowledged_at": "timestamp?",
        },
        "SELECT public_account_id, created_at, discord_build_indexing_enabled, title_baseline, time_zone, "
        "privacy_notice_version, privacy_notice_acknowledged_at FROM accounts WHERE id = :account",
    ),
    Section(
        "profile",
        {
            "display_name": "string?",
            "bio": "string?",
            "pronouns": "string?",
            "hidden": "boolean",
            "avatar_identity_id": "id?",
        },
        "SELECT display_name, bio, pronouns, hidden, avatar_identity_id FROM creators WHERE account_id = :account",
    ),
    Section(
        "identities",
        {
            "id": "id",
            "provider": "string",
            "subject": "string",
            "display_name": "string?",
            "username": "string?",
            "verified_at": "timestamp?",
            "is_public": "boolean",
        },
        "SELECT id, provider, subject, display_name, username, verified_at, is_public FROM account_identities WHERE account_id = :account ORDER BY id",
    ),
    Section(
        "discord_language_preferences",
        {"discord_id": "id", "locale": "string"},
        f"SELECT discord_id, locale FROM discord_locale_preferences WHERE discord_id IN ({_DISCORD_IDS}) ORDER BY discord_id",
    ),
    Section(
        "handles",
        {
            "id": "id",
            "platform": "string",
            "value": "string",
            "stable_id": "string?",
            "label": "string?",
            "is_public": "boolean",
        },
        "SELECT id, platform, value, stable_id, label, is_public FROM creator_handles "
        "WHERE creator_id IN (SELECT account_creator_ids(:account)) ORDER BY id",
    ),
    Section(
        "creator_suggestions",
        {
            "id": "id",
            "created_at": "timestamp",
            "status": "string",
            "resolved_at": "timestamp?",
            "display_name": "string?",
            "handles": "json",
            "removed_handles": "json",
            "selected_credits": "json",
            "approved_credit_ids": "json",
            "source": "string",
        },
        # Which creator holds a contested credit, and what staff decided about a handle, are not the suggester's data.
        "SELECT id, created_at, status, resolved_at, display_name, "
        "(SELECT coalesce(jsonb_agg(item - 'decision'), '[]') FROM jsonb_array_elements(handles) item) AS handles, "
        "removed_handles, "
        "(SELECT coalesce(jsonb_object_agg(key, value - 'creator_id'), '{}') FROM jsonb_each(selected_credits)) "
        "AS selected_credits, approved_credit_ids, source "
        "FROM creator_suggestions WHERE suggested_by_account_id = :account ORDER BY id",
    ),
    Section(
        "submitted_builds",
        {
            "id": "id",
            "source_submission_draft_id": "id?",
            "category": "string",
            "display_name": "string?",
            "description": "string?",
            "submission_status": "integer",
            "width": "integer?",
            "height": "integer?",
            "depth": "integer?",
            "version_spec": "json",
            "submission_time": "timestamp?",
        },
        "SELECT id, source_submission_draft_id, category, display_name, description, submission_status, width, height, depth, version_spec, submission_time "
        "FROM builds WHERE submitter_account_id = :account ORDER BY id",
    ),
    Section(
        "build_links",
        {"build_id": "id", "url": "string", "media_type": "string?"},
        "SELECT l.build_id, l.url, l.media_type FROM build_links l JOIN builds b ON b.id = l.build_id WHERE b.submitter_account_id = :account ORDER BY l.build_id,l.url",
    ),
    Section(
        "build_catalogue_entries",
        {"build_id": "id", "catalogue": "string", "entry_id": "string"},
        "SELECT e.build_id, e.catalogue, e.entry_id FROM build_catalogue_entries e JOIN builds b ON b.id = e.build_id WHERE b.submitter_account_id = :account ORDER BY e.build_id, e.catalogue",
    ),
    Section(
        "drafts",
        {
            "id": "id",
            "schema_id": "string",
            "schema_revision": "integer",
            "category": "string",
            "status": "string",
            "answers": "json",
            "created_at": "timestamp",
            "updated_at": "timestamp",
        },
        "SELECT id, schema_id, schema_revision, category, status, answers, created_at, updated_at FROM submission_drafts WHERE owner_account_id = :account ORDER BY id",
    ),
    Section(
        "unsaved_build_edits",
        {"build_id": "id", "answers": "json", "saved_at": "timestamp"},
        "SELECT build_id, answers, saved_at FROM staged_build_edits WHERE account_id = :account ORDER BY build_id",
    ),
    Section(
        "draft_media",
        {"draft_id": "id", "upload_id": "id", "discarded": "boolean"},
        "SELECT m.draft_id, m.upload_id, m.discarded FROM media_draft_references m JOIN submission_drafts d ON d.id = m.draft_id WHERE d.owner_account_id = :account ORDER BY m.draft_id,m.upload_id",
    ),
    Section(
        "draft_schematics",
        {"draft_id": "id", "source_id": "id", "is_primary": "boolean", "discarded": "boolean"},
        "SELECT l.draft_id, l.source_id, l.is_primary, l.discarded FROM submission_draft_schematics l "
        "JOIN submission_drafts d ON d.id = l.draft_id WHERE d.owner_account_id = :account ORDER BY l.draft_id,l.source_id",
    ),
    Section(
        "draft_source_files",
        {
            "draft_id": "id",
            "id": "id",
            "filename": "string",
            "content_type": "string?",
            "size": "integer",
            "source_message_id": "id?",
        },
        "SELECT d.id AS draft_id, f.id, f.filename, f.content_type, f.size, f.source_message_id "
        "FROM submission_drafts d CROSS JOIN LATERAL jsonb_to_recordset(d.source_files) "
        "AS f(id text, filename text, content_type text, size bigint, source_message_id text) "
        "WHERE d.owner_account_id = :account ORDER BY d.id, f.id",
    ),
    Section(
        "media_uploads",
        {
            "id": "id",
            "draft_id": "id",
            "kind": "string",
            "source_content_type": "string",
            "source_byte_size": "integer",
            "source_sha256": "string",
            "created_at": "timestamp",
            "raw_deleted_at": "timestamp?",
        },
        "SELECT u.id, u.draft_id, u.kind, u.source_content_type, u.source_byte_size, u.source_sha256, "
        "u.created_at, u.raw_deleted_at FROM media_uploads u JOIN submission_drafts d ON d.id = u.draft_id "
        "WHERE d.owner_account_id = :account ORDER BY u.id",
    ),
    Section(
        "draft_media_artifacts",
        {
            "draft_id": "id",
            "upload_id": "id",
            "role": "string",
            "content_type": "string",
            "byte_size": "integer",
            "sha256": "string",
            "download_path": "string",
        },
        "SELECT r.draft_id, a.upload_id, a.role, a.content_type, a.byte_size, a.sha256, "
        "format('/v1/submissions/drafts/%s/media/%s/artifacts/%s', r.draft_id, a.upload_id, a.role) AS download_path "
        "FROM media_draft_references r JOIN submission_drafts d ON d.id = r.draft_id "
        "JOIN media_normalization_jobs j ON j.upload_id = r.upload_id "
        "JOIN media_artifacts a ON a.upload_id = r.upload_id "
        "JOIN media_artifact_objects o ON o.object_key = a.object_key "
        "WHERE d.owner_account_id = :account AND NOT r.discarded AND j.status = 'completed' "
        "AND o.deleted_at IS NULL AND a.role IN ('output', 'video_thumbnail') "
        "ORDER BY r.draft_id, a.upload_id, a.role",
    ),
    Section(
        "schematics",
        {
            "id": "id",
            "filename": "string",
            "byte_size": "integer?",
            "sha256": "string?",
            "state": "string",
            "created_at": "timestamp",
            "updated_at": "timestamp",
        },
        "SELECT id, filename, byte_size, sha256, state, created_at, updated_at FROM submission_schematic_sources "
        "WHERE owner_account_id = :account OR uploaded_by_account_id = :account ORDER BY id",
    ),
    Section(
        "catalogue_preferences",
        {"scope": "string", "filters": "string", "sort": "string"},
        "SELECT scope, filters, sort FROM catalogue_preferences WHERE account_id = :account ORDER BY scope",
    ),
    Section(
        "notification_preferences",
        {"web_enabled": "boolean", "dm_enabled": "boolean", "dm_suspended_at": "timestamp?", "dm_locale": "string?"},
        "SELECT web_enabled, dm_enabled, dm_suspended_at, dm_locale FROM notification_profiles WHERE account_id = :account",
    ),
    Section(
        "notification_subscriptions",
        {
            "id": "id",
            "kind": "string",
            "creator_id": "id?",
            "record_id": "id?",
            "record_scope": "string?",
            "filter": "json?",
            "search_query": "string?",
            "enabled": "boolean",
        },
        "SELECT id, kind, creator_id, record_id, record_scope, filter, search_query, enabled FROM notification_subscriptions "
        "WHERE account_id = :account ORDER BY id",
    ),
    Section(
        "notifications",
        {
            "id": "id",
            "kind": "string",
            "payload": "json",
            "web_visible": "boolean",
            "created_at": "timestamp",
            "read_at": "timestamp?",
        },
        "SELECT id, kind, payload, web_visible, created_at, read_at FROM notifications "
        "WHERE account_id = :account AND kind <> 'staff_build_submitted' ORDER BY id",
    ),
    Section(
        "catalogue_reports",
        {
            "id": "id",
            "build_id": "id?",
            "record_id": "id?",
            "kind": "string",
            "category": "string?",
            "note": "string?",
            "status": "string",
            "created_at": "timestamp",
            "resolved_at": "timestamp?",
        },
        "SELECT id, build_id, record_id, kind, category, note, status, created_at, resolved_at "
        "FROM catalogue_reports WHERE reporter_id = :account ORDER BY id",
    ),
    Section(
        "conversation_entries",
        {
            "id": "id",
            "build_id": "id",
            "submission_id": "id?",
            "kind": "string",
            "event": "string?",
            "body": "string?",
            "reasons": "json",
            "written_by_you": "boolean",
            "created_at": "timestamp",
        },
        # What the account wrote anywhere, and what everyone else wrote to it about its submissions.
        "SELECT entry.id, conversation.build_id, submission.id AS submission_id, entry.kind, entry.event, "
        "entry.body, entry.reasons, entry.author_account_id IS NOT DISTINCT FROM :account AS written_by_you, "
        "entry.created_at FROM conversation_entries AS entry "
        "JOIN conversations AS conversation ON conversation.id = entry.conversation_id "
        "LEFT JOIN build_submissions AS submission ON submission.build_id = conversation.build_id AND ("
        "submission.id = conversation.edit_submission_id "
        "OR (conversation.edit_submission_id IS NULL AND submission.edit_vote_id IS NULL)) "
        "WHERE entry.author_account_id = :account "
        "OR (entry.kind <> 'note' AND submission.submitter_account_id = :account) "
        "ORDER BY entry.id",
    ),
    Section(
        "votes",
        {
            "id": "id",
            "vote_session_id": "id",
            "option_identifier": "string",
            "guild_id": "id?",
            "emoji": "string?",
            "weight": "number",
            "reasons": "json",
        },
        "SELECT id, vote_session_id, option_identifier, guild_id, emoji, weight, reasons FROM votes "
        f"WHERE account_id = :account OR discord_user_id IN ({_DISCORD_IDS}) ORDER BY id",
    ),
    Section(
        "vote_ballot_events",
        {
            "id": "id",
            "vote_session_id": "id",
            "change": "string",
            "option_identifier": "string?",
            "guild_id": "id?",
            "emoji": "string?",
            "weight": "number?",
            "recorded_at": "timestamp",
        },
        "SELECT id, vote_session_id, change, option_identifier, guild_id, emoji, weight, recorded_at "
        f"FROM vote_ballot_events WHERE account_id = :account OR discord_user_id IN ({_DISCORD_IDS}) ORDER BY id",
    ),
    Section(
        "authored_vote_sessions",
        {
            "id": "id",
            "kind": "string",
            "status": "string",
            "result": "string",
            "created_at": "timestamp",
            "question": "string?",
            "description": "string?",
            "visibility": "string?",
            "scope": "string?",
            "multiple_choice": "boolean?",
            "winner_count": "integer?",
            "announce_in_channels": "boolean?",
            "announcement_channel_id": "id?",
            "announce_to_author": "boolean?",
            "guild_id": "id?",
        },
        "SELECT v.id, v.kind, v.status, v.result, v.created_at, p.question, p.description, "
        "p.visibility, p.scope, p.multiple_choice, p.winner_count, "
        "p.announce_in_channels, p.announcement_channel_id, p.announce_to_author, p.guild_id "
        "FROM vote_sessions v LEFT JOIN generic_vote_sessions p ON p.vote_session_id = v.id "
        "WHERE v.author_account_id = :account ORDER BY v.id",
    ),
    Section(
        "authored_vote_options",
        {
            "vote_session_id": "id",
            "identifier": "string",
            "choice": "string",
            "label": "string?",
            "position": "integer",
            "multiplier": "number",
        },
        "SELECT o.vote_session_id, o.identifier, o.choice, o.label, o.position, o.multiplier "
        "FROM vote_session_options o JOIN vote_sessions v ON v.id = o.vote_session_id "
        "WHERE v.author_account_id = :account ORDER BY o.vote_session_id, o.position, o.identifier",
    ),
    Section(
        "authored_poll_role_weights",
        {"vote_session_id": "id", "role_id": "id", "multiplier": "number"},
        "SELECT w.vote_session_id, w.role_id, w.multiplier "
        "FROM generic_vote_role_weights w JOIN vote_sessions v ON v.id = w.vote_session_id "
        "WHERE v.author_account_id = :account ORDER BY w.vote_session_id, w.role_id",
    ),
    Section(
        "scheduled_polls",
        {
            "id": "id",
            "discord_id": "id",
            "guild_id": "id",
            "channel_id": "id",
            "starts": "timestamp",
            "next_attempt": "timestamp?",
            "failures": "integer",
            "settings": "json",
        },
        "SELECT id, discord_id, guild_id, channel_id, starts, next_attempt, failures, settings "
        "FROM poll_schedules WHERE account_id = :account ORDER BY id",
    ),
    Section(
        "shared_draft_access",
        {"draft_id": "id", "added_at": "timestamp"},
        "SELECT draft_id, added_at FROM submission_draft_editors WHERE account_id = :account ORDER BY draft_id",
    ),
    Section(
        "draft_changes",
        {
            "id": "id",
            "draft_id": "id",
            "base_revision": "integer",
            "resulting_revision": "integer",
            "operations": "json",
            "applied_at": "timestamp",
        },
        "SELECT id, draft_id, base_revision, resulting_revision, operations, applied_at FROM submission_draft_changes "
        "WHERE actor_account_id = :account ORDER BY id",
    ),
    Section(
        "discord_posts",
        {
            "id": "id",
            "guild_id": "id?",
            "channel_id": "id?",
            "content": "string?",
            "created_at": "timestamp?",
            "observed_at": "timestamp",
            "edited_at": "timestamp?",
            "deleted_at": "timestamp?",
        },
        "SELECT id, guild_id, channel_id, content, created_at, observed_at, edited_at, deleted_at FROM messages "
        f"WHERE author_id IN ({_DISCORD_IDS}) ORDER BY id",
    ),
    Section(
        "starboard_reactions",
        {
            "starboard_id": "id",
            "message_id": "id",
            "emoji": "string",
            "direction": "string",
            "weight": "number",
            "created_at": "timestamp",
        },
        "SELECT starboard_id, origin_message_id AS message_id, emoji, direction, weight, created_at FROM starboard_votes "
        f"WHERE user_id IN ({_DISCORD_IDS}) ORDER BY origin_message_id, starboard_id",
    ),
    Section(
        "inferred_builds",
        {"id": "id", "state": "string", "expires_at": "timestamp?", "builds": "json"},
        # The inputs and source messages can quote other people.
        "SELECT id, state, expires_at, jsonb_path_query_array(candidates, '$[*].spec') AS builds "
        "FROM submission_inference_runs WHERE owner_account_id = :account ORDER BY id",
    ),
    Section(
        "build_recalculations",
        {
            "id": "id",
            "build_id": "id?",
            "source_message_id": "id",
            "before": "json",
            "after": "json",
            "created_at": "timestamp",
            "applied_at": "timestamp?",
        },
        "SELECT id, build_id, source_message_id, before, after, created_at, applied_at FROM submission_revision_proposals "
        "WHERE owner_account_id = :account ORDER BY created_at, id",
    ),
    Section(
        "build_schematics",
        {
            "id": "id",
            "build_id": "id",
            "original_filename": "string?",
            "file_sha256": "string",
            "visibility": "string",
            "license_code": "string?",
            "uploaded": "boolean",
            "rights_attested": "boolean",
            "attached_at": "timestamp",
            "rights_attested_at": "timestamp?",
            "published_at": "timestamp?",
            "withdrawn_at": "timestamp?",
        },
        "SELECT id, build_id, original_filename, file_sha256, visibility, license_code, "
        "uploaded_by_account_id IS NOT DISTINCT FROM :account AS uploaded, "
        "rights_attested_by_account_id IS NOT DISTINCT FROM :account AS rights_attested, "
        "attached_at, rights_attested_at, published_at, withdrawn_at FROM build_schematics "
        "WHERE uploaded_by_account_id = :account OR rights_attested_by_account_id = :account ORDER BY id",
    ),
    Section(
        "build_tags",
        {"build_id": "id", "tag": "string", "value": "string?", "created_at": "timestamp"},
        "SELECT a.build_id, t.display_name AS tag, "
        "COALESCE(a.text_value, a.numeric_value::text, a.boolean_value::text) AS value, a.created_at "
        "FROM build_tag_assignments a JOIN tag_definitions t ON t.id = a.tag_id "
        "WHERE a.created_by_account_id = :account ORDER BY a.build_id, a.tag_id",
    ),
    Section(
        "tags_created",
        {
            "id": "id",
            "display_name": "string",
            "description": "string?",
            "moderation_status": "string",
            "created_at": "timestamp",
        },
        "SELECT id, display_name, description, moderation_status, created_at FROM tag_definitions "
        "WHERE created_by_account_id = :account ORDER BY id",
    ),
    Section(
        "build_version_reports",
        {
            "id": "id",
            "build_id": "id",
            "version_id": "id",
            "outcome": "string",
            "server_key": "string?",
            "server_only": "boolean",
            "status": "string",
            "reported_at": "timestamp",
            "settled_at": "timestamp?",
        },
        "SELECT id, build_id, version_id, outcome, server_key, server_only, status, reported_at, settled_at "
        "FROM build_version_reports WHERE account_id = :account ORDER BY id",
    ),
    Section(
        "build_source_confirmations",
        {"build_id": "id", "revision": "integer", "confirmed_at": "timestamp"},
        "SELECT build_id, revision, confirmed_at FROM build_source_confirmations "
        "WHERE account_id = :account ORDER BY build_id, revision",
    ),
    Section(
        "api_keys",
        {
            "key_id": "string",
            "label": "string",
            "scopes": "string[]",
            "created_at": "timestamp",
            "expires_at": "timestamp?",
            "revoked_at": "timestamp?",
            "last_used_at": "timestamp?",
            "last_used_ip": "string?",
        },
        "SELECT key_id, label, scopes, created_at, expires_at, revoked_at, last_used_at, "
        "host(last_used_ip) AS last_used_ip FROM api_keys WHERE owner_account_id = :account ORDER BY id",
    ),
    Section(
        "minecraft_servers",
        {
            "id": "id",
            "label": "string",
            "public_profile_enabled": "boolean",
            "public_display_name": "string?",
            "public_address": "string?",
            "public_description": "string?",
            "public_website_url": "string?",
            "sponsor_opt_in": "boolean",
            "created_at": "timestamp",
            "rotated_at": "timestamp?",
            "revoked_at": "timestamp?",
        },
        "SELECT id, label, public_profile_enabled, public_display_name, public_address, public_description, "
        "public_website_url, sponsor_opt_in, created_at, rotated_at, revoked_at FROM minecraft_paper_installations "
        "WHERE owner_account_id = :account ORDER BY created_at, id",
    ),
    Section(
        "browser_sessions",
        {
            "id": "id",
            "user_agent": "string?",
            "created_at": "timestamp",
            "last_seen_at": "timestamp",
            "expires_at": "timestamp",
            "revoked_at": "timestamp?",
        },
        "SELECT id, user_agent, created_at, last_seen_at, expires_at, revoked_at FROM web_sessions "
        "WHERE account_id = :account ORDER BY id",
    ),
    Section(
        "cli_devices",
        {
            "id": "id",
            "label": "string",
            "created_at": "timestamp",
            "last_used_at": "timestamp",
            "revoked_at": "timestamp?",
        },
        "SELECT id, label, created_at, last_used_at, revoked_at FROM cli_devices WHERE account_id = :account ORDER BY id",
    ),
    Section(
        "minecraft_grants",
        {
            "id": "id",
            "java_uuid": "id",
            "origin": "string",
            "installation_id": "id?",
            "issued_at": "timestamp",
            "expires_at": "timestamp",
            "revoked_at": "timestamp?",
        },
        "SELECT id, java_uuid, origin, installation_id, issued_at, expires_at, revoked_at "
        "FROM minecraft_player_grants WHERE account_id = :account ORDER BY id",
    ),
    Section(
        "permission_grants",
        {
            "id": "id",
            "pattern": "string",
            "effect": "integer",
            "scope_guild_id": "id?",
            "granted_at": "timestamp",
            "expires_at": "timestamp?",
        },
        "SELECT id, pattern, effect, scope_guild_id, granted_at, expires_at FROM permission_grants "
        "WHERE subject_account_id = :account ORDER BY id",
    ),
    Section(
        "permission_role_assignments",
        {
            "id": "id",
            "role": "string",
            "scope_guild_id": "id?",
            "granted_at": "timestamp",
            "expires_at": "timestamp?",
        },
        "SELECT a.id, r.slug AS role, a.scope_guild_id, a.granted_at, a.expires_at FROM permission_role_assignments a "
        "JOIN permission_roles r ON r.id = a.role_id WHERE a.subject_account_id = :account ORDER BY a.id",
    ),
)


async def submission_rows(session: AsyncSession, account_id: int) -> AsyncIterator[dict[str, object]]:
    rows = await session.stream_scalars(
        select(BuildSubmission)
        .where(BuildSubmission.submitter_account_id == account_id)
        .order_by(BuildSubmission.id)
        .execution_options(yield_per=64)
    )
    try:
        async for row in rows:
            yield {
                "id": str(row.id),
                "build_id": str(row.build_id),
                "submitted_at": str(row.submitted_at),
                "content": row.visible_content,
                "decision": row.decision,
            }
    finally:
        await rows.close()


class AccountExports:
    def __init__(self, snapshots: ExportSnapshots[UnitOfWork], *, actor: Actor):
        self._actor = actor
        self.snapshots = snapshots

    async def download(self, file_format: ExportFormat) -> Download:
        """Export the acting account's records and activity."""
        account_id = self._actor.require_account_id()
        async with self.snapshots() as snapshot:
            session = snapshot.session
            credits = attributed_credits(viewers=(account_id,))
            credit_section = Section(
                "credits",
                {"build_id": "id", "display_name": "string?", "name": "string", "role": "string"},
                select(credits.c.build_id, Build.display_name, credits.c.name, credits.c.role)
                .join(Build, Build.id == credits.c.build_id)
                .where(credits.c.account_id == account_id, Build.submission_status == BuildStatus.APPROVED)
                .order_by(credits.c.build_id, credits.c.position),
            )
            tables = [
                ExportTable(section.name, section.columns, section.rows(session, account_id))
                for section in (*SECTIONS, credit_section)
            ]
            tables.append(
                ExportTable(
                    "submissions",
                    {
                        "id": "id",
                        "build_id": "id",
                        "submitted_at": "timestamp",
                        "content": "json",
                        "decision": "string",
                    },
                    submission_rows(session, account_id),
                )
            )
            return await encode_export(tables, file_format)
