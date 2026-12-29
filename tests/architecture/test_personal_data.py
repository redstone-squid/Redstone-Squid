"""Data that identifies a person has a stated fate in account deletion and in the account download.

`test_account_deletion.py` covers foreign keys to accounts. This also covers people recorded by a
Discord ID, a username or similar, which no foreign key reveals. A failure here means a schema change
stores something about a person: delete and export it, or say here why not.
"""

import re

from squid.core.accounts.infrastructure.account_deletion import ERASED_REFERENCES
from squid.core.accounts.infrastructure.export import SECTIONS
from squid.core.persistence.base import Base
from squid.core.persistence.model_registry import account_models

_IDENTIFIES_A_PERSON = re.compile(
    r"(^|_)(account|user|author|member|operator|creator|reviewer|owner|discord|java|minecraft)(_\w+)?_(id|uuid)$"
    r"|(^|_)(subject|username|email|user_agent|actor|declared_author|ip)$|_by$"
)
_ERASED_TABLES = {reference.table_name for reference in ERASED_REFERENCES}
_BOOKKEEPING = {"revision", "created_at", "updated_at"}

# People recorded without a foreign key, in tables that deletion does not empty for the account.
_DELETION = {
    "accounts.public_account_id": "opaque, and answers to nothing once deleted",
    "build_credits.subject": "cleared or removed with the credit",
    "build_credits.username": "cleared or removed with the credit",
    "build_edit_history.actor_account_id": "names only the tombstone",
    "build_schematics.declared_author": "public credit written by the submitter",
    "discord_locale_preferences.discord_id": "erased by linked Discord ID",
    "discord_title_preferences.discord_id": "moves to the account when the ID is linked",
    "edit_operations.actor": "deleted when the operation expires",
    "messages.author_id": "kept, as the privacy policy says",
    "profile_clear_audit.account_id": "names only the tombstone",
    "profile_clear_audit.actor_account_id": "names only the tombstone",
    "public_account_redirects.retired_public_account_id": "opaque, and answers to nothing once deleted",
    "runtime_settings.redstoner_starboard_author_id": "a bot, not a person",
}
_DELETION_UNDECIDED = {
    "case_staff_role_holders.discord_user_id",
    "impersonation_sessions.operator_id",
    "impersonation_sessions.target_discord_id",
    "starboard_sources.approved_by",
    "starboard_votes.target_author_id",
    "starboard_votes.user_id",
    "verification_attempts.subject",
    "verification_codes.minecraft_uuid",
    "verification_codes.username",
    "vote_ballot_events.discord_user_id",
    "votes.discord_user_id",
}
"""Still identify someone after deletion. Shrink this list; adding to it needs the maintainers' agreement."""

_NOT_EXPORTED = {
    "account_merge_tickets": "short-lived secret",
    "build_credits": "exported by the credits table",
    "build_edit_history": "history of the build, not the account",
    "build_submissions": "exported by the submissions table",
    "cli_device_enrollments": "short-lived secret",
    "discord_title_preferences": "exported from the account, where linking moves it",
    "edit_operations": "expires within a day",
    "minecraft_player_challenges": "short-lived secret",
    "notification_deliveries": "send queue for exported notifications",
    "permission_role_includes": "staff action",
    "permission_role_patterns": "staff action",
    "permission_roles": "staff action",
    "profile_clear_audit": "staff action",
    "public_account_redirects": "opaque old IDs",
    "runtime_setting_changes": "staff action",
    "runtime_settings": "a bot, not a person",
    "submission_finalization_jobs": "work queue for exported drafts",
    "tag_review_actions": "staff action",
}
_EXPORT_UNDECIDED = {
    "api_keys",
    "build_lineage_confirmations",
    "build_schematics",
    "build_tag_assignments",
    "build_version_reports",
    "case_staff_role_holders",
    "impersonation_sessions",
    "messages",
    "minecraft_paper_installations",
    "permission_audit_log",
    "starboard_sources",
    "starboard_votes",
    "submission_inference_runs",
    "submission_revision_proposals",
    "tag_definitions",
    "verification_attempts",
    "verification_codes",
}
"""Missing from the account download. Shrink this list; adding to it needs the maintainers' agreement."""

_COLUMNS_NOT_EXPORTED = {
    "account_identities.avatar_key": "public Discord avatar hash",
    "cli_devices.client_instance_id": "internal",
    "cli_devices.public_key": "credential",
    "creator_alias_claims.resolved_by_account_id": "names a staff member",
    "minecraft_player_grants.challenge_id": "internal",
    "minecraft_player_grants.installation_credential_version": "internal",
    "minecraft_player_grants.token_hash": "credential",
    "notifications.event_id": "internal",
    "notifications.source_key": "internal",
    "permission_grants.granted_by_account_id": "names a staff member",
    "permission_grants.reason": "staff note",
    "permission_grants.subject_guild_id": "set only for Discord roles",
    "permission_grants.subject_role_id": "set only for Discord roles",
    "permission_role_assignments.granted_by_account_id": "names a staff member",
    "permission_role_assignments.reason": "staff note",
    "permission_role_assignments.subject_guild_id": "set only for Discord roles",
    "permission_role_assignments.subject_role_id": "set only for Discord roles",
    "web_sessions.token_hash": "credential",
}

_accounts = account_models.Account.__table__
_personal = {
    f"{table.name}.{column.name}": any(key.column.table is _accounts for key in column.foreign_keys)
    for table in Base.metadata.tables.values()
    for column in table.columns
    if any(key.column.table is _accounts for key in column.foreign_keys)
    or (_IDENTIFIES_A_PERSON.search(column.name) and not column.foreign_keys)
}
"""Columns that identify a person, and whether each is a foreign key to accounts."""


def test_people_recorded_without_an_account_have_a_deletion_disposition() -> None:
    unlinked = {
        name
        for name, is_reference in _personal.items()
        if not is_reference and name.split(".")[0] not in _ERASED_TABLES
    }
    assert not _DELETION.keys() & _DELETION_UNDECIDED
    assert _DELETION.keys() | _DELETION_UNDECIDED == unlinked


def test_the_account_download_covers_every_table_about_the_account() -> None:
    queries = " ".join(str(section.query) for section in SECTIONS)
    exported = {name for name in Base.metadata.tables if re.search(rf"\bFROM {name}\b", queries)}
    personal = {name.split(".")[0] for name in _personal}
    assert not _NOT_EXPORTED.keys() & _EXPORT_UNDECIDED
    assert _NOT_EXPORTED.keys() | _EXPORT_UNDECIDED == personal - exported


def test_the_account_download_covers_every_column_of_the_accounts_own_tables() -> None:
    omitted = set[str]()
    for name in _ERASED_TABLES:
        queries = " ".join(str(section.query) for section in SECTIONS if f" FROM {name} " in str(section.query))
        if queries:
            omitted |= {
                f"{name}.{column.name}"
                for column in Base.metadata.tables[name].columns
                if column.name not in _BOOKKEEPING and not re.search(rf"\b{column.name}\b", queries)
            }
    assert _COLUMNS_NOT_EXPORTED.keys() == omitted
