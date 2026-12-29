"""Read the caller's account download from one read-only PostgreSQL snapshot."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Select, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from squid.core.accounts.infrastructure.attribution import attributed_credits
from squid.core.actors import Actor
from squid.core.builds.domain import BuildStatus
from squid.core.builds.models import Build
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
        "SELECT e.collection_id, e.id, e.position, e.note, e.build_id, e.record_id, e.tag_id, a.public_account_id AS creator_id "
        "FROM collection_entries e JOIN collections c ON c.id = e.collection_id LEFT JOIN accounts a ON a.id = e.creator_id "
        "WHERE c.owner_account_id = :account ORDER BY e.collection_id, e.position",
    ),
    Section(
        "account",
        {
            "public_account_id": "id",
            "created_at": "timestamp",
            "discord_build_indexing_enabled": "boolean",
            "title_baseline": "integer[]?",
            "privacy_notice_version": "string?",
            "privacy_notice_acknowledged_at": "timestamp?",
        },
        "SELECT public_account_id, created_at, discord_build_indexing_enabled, title_baseline, privacy_notice_version, "
        "privacy_notice_acknowledged_at FROM accounts WHERE id = :account",
    ),
    Section(
        "profile",
        {
            "display_name": "string?",
            "bio": "string?",
            "pronouns": "string?",
            "links": "json",
            "hidden": "boolean",
            "avatar_identity_id": "id?",
        },
        "SELECT display_name, bio, pronouns, links, hidden, avatar_identity_id FROM account_profiles WHERE account_id = :account",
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
        "SELECT p.discord_id, p.locale FROM discord_locale_preferences p JOIN account_identities i "
        "ON i.provider = 'discord' AND i.subject = p.discord_id::text WHERE i.account_id = :account ORDER BY p.discord_id",
    ),
    Section(
        "claims",
        {
            "id": "id",
            "alias": "string",
            "status": "string",
            "created_at": "timestamp",
            "resolved_at": "timestamp?",
            "approved_credit_ids": "json",
        },
        "SELECT c.id, a.name AS alias, c.status, c.created_at, c.resolved_at, c.approved_credit_ids "
        "FROM creator_alias_claims c JOIN creator_aliases a ON a.id = c.alias_id WHERE c.account_id = :account ORDER BY c.id",
    ),
    Section(
        "claim_selections",
        {"claim_id": "id", "credit_id": "id", "build_id": "id"},
        "SELECT c.id AS claim_id, item.key AS credit_id, item.value->>'build_id' AS build_id "
        "FROM creator_alias_claims c CROSS JOIN LATERAL jsonb_each(c.selected_credits) item "
        "WHERE c.account_id = :account ORDER BY c.id, item.key",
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
            "compatibility": "json",
            "version_spec": "string?",
            "submission_time": "timestamp?",
        },
        "SELECT id, source_submission_draft_id, category, display_name, description, submission_status, width, height, depth, release_declaration AS compatibility, version_spec, submission_time "
        "FROM builds WHERE submitter_account_id = :account ORDER BY id",
    ),
    Section(
        "build_links",
        {"build_id": "id", "url": "string", "media_type": "string?"},
        "SELECT l.build_id, l.url, l.media_type FROM build_links l JOIN builds b ON b.id = l.build_id WHERE b.submitter_account_id = :account ORDER BY l.build_id,l.url",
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
        },
        "SELECT id, vote_session_id, option_identifier, guild_id, emoji, weight FROM votes "
        "WHERE account_id = :account ORDER BY id",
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
        "FROM vote_ballot_events WHERE account_id = :account ORDER BY id",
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
            "visibility": "string?",
            "scope": "string?",
            "guild_id": "id?",
        },
        "SELECT v.id, v.kind, v.status, v.result, v.created_at, p.question, p.visibility, p.scope, p.guild_id "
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
