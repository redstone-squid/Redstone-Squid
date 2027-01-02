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
# The bot also keeps records of Discord users as such, whether or not they have an account.
_DELETION = {
    "accounts.public_account_id": "opaque, and answers to nothing once deleted",
    "build_credits.subject": "cleared or removed with the credit",
    "build_credits.username": "cleared or removed with the credit",
    "build_edit_history.actor_account_id": "names only the tombstone",
    "build_schematics.declared_author": "public credit written by the submitter",
    "case_staff_role_holders.discord_user_id": "kept until the bot takes the role back",
    "discord_locale_preferences.discord_id": "erased by linked Discord ID",
    "discord_title_preferences.discord_id": "moves to the account when the ID is linked",
    "edit_operations.actor": "deleted when the operation expires",
    "impersonation_sessions.operator_id": "staff audit",
    "impersonation_sessions.target_discord_id": "staff audit",
    "messages.author_id": "kept, as the privacy policy says",
    "profile_clear_audit.account_id": "names only the tombstone",
    "profile_clear_audit.actor_account_id": "names only the tombstone",
    "runtime_settings.redstoner_starboard_author_id": "a bot, not a person",
    "starboard_sources.approved_by": "record of a server admin's approval",
    "starboard_votes.target_author_id": "Discord activity, kept as the privacy policy says",
    "starboard_votes.user_id": "Discord activity, kept as the privacy policy says",
    "verification_attempts.subject": "limits code guessing",
    "verification_codes.minecraft_uuid": "replaced by the player's next code",
    "verification_codes.username": "replaced by the player's next code",
    "vote_ballot_events.discord_user_id": "Discord activity, kept as the privacy policy says",
    "votes.discord_user_id": "Discord activity, kept as the privacy policy says",
}

_NOT_EXPORTED = {
    "account_merge_tickets": "short-lived secret",
    "build_credits": "exported by the credits table",
    "build_edit_history": "history of the build, not the account",
    "build_submissions": "exported by the submissions table",
    "case_staff_role_holders": "the member's own Discord role",
    "cli_device_enrollments": "short-lived secret",
    "discord_title_preferences": "exported from the account, where linking moves it",
    "edit_operations": "expires within a day",
    "impersonation_sessions": "staff audit",
    "minecraft_player_challenges": "short-lived secret",
    "notification_deliveries": "send queue for exported notifications",
    "permission_audit_log": "staff audit",
    "permission_role_includes": "staff action",
    "permission_role_patterns": "staff action",
    "permission_roles": "staff action",
    "profile_clear_audit": "staff action",
    "runtime_setting_changes": "staff action",
    "runtime_settings": "a bot, not a person",
    "starboard_sources": "server settings",
    "submission_finalization_jobs": "work queue for exported drafts",
    "tag_review_actions": "staff action",
    "verification_attempts": "limits code guessing",
    "verification_codes": "short-lived secret",
}
_COLUMNS_NOT_EXPORTED = {
    "account_identities.avatar_key": "public Discord avatar hash",
    "api_keys.created_by_account_id": "may name a staff member",
    "api_keys.secret_hash": "credential",
    "cli_devices.client_instance_id": "internal",
    "cli_devices.public_key": "credential",
    "creators.canonical_id": "empty for the account's own page",
    "creators.id": "internal",
    "creators.merged_into_id": "empty for the account's own page",
    "creators.provisional": "never set for an account's own page",
    "creators.public_id": "the same as the account's public ID",
    "minecraft_paper_installations.credential_version": "internal",
    "minecraft_paper_installations.secret_hash": "credential",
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
    assert _DELETION.keys() == unlinked


def test_the_account_download_covers_every_table_about_the_account() -> None:
    queries = " ".join(str(section.query) for section in SECTIONS)
    exported = {name for name in Base.metadata.tables if re.search(rf"\bFROM {name}\b", queries)}
    personal = {name.split(".")[0] for name in _personal}
    assert _NOT_EXPORTED.keys() == personal - exported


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
