"""Move an absorbed account's data to the surviving account in one transaction.

Each feature resolves its own collisions: duplicate ballots, subscriptions,
permission grants, and pending alias claims do not all follow the same policy.
After those changes, the absorbed account is deleted and its public creator ID
leads to the survivor. The survivor's page and consent receipt remain its own;
the absorbed creator's page is emptied.

The caller supplies recent proof of both accounts and owns commit or rollback.
This module locks the account rows in ID order before calling the feature merge
functions, so concurrent merges use the same lock order.
"""

from sqlalchemy import Delete, and_, column, delete, select, table, text, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from squid.core.accounts.domain import AccountMerge, ClaimStatus
from squid.core.accounts.errors import AccountNotFoundError
from squid.core.accounts.models import Account as AccountModel
from squid.core.accounts.models import AliasClaim as CreatorAliasClaimModel
from squid.core.accounts.models import Creator
from squid.core.notifications.infrastructure.account_merge import merge_account_notifications
from squid.core.permissions.infrastructure.account_merge import merge_permissions
from squid.core.persistence.account_merge import AccountMergeContext, AccountReference, move_account_references
from squid.core.submissions.infrastructure.account_merge import merge_submissions
from squid.core.voting.infrastructure.account_merge import merge_voting

IDENTITY_PROFILE_REFERENCES = (
    AccountReference("collections", "owner_account_id"),
    AccountReference("minecraft_paper_installations", "owner_account_id"),
    AccountReference("minecraft_player_challenges", "approved_by_account_id"),
    AccountReference("minecraft_player_grants", "account_id"),
    AccountReference("api_keys", "owner_account_id"),
    AccountReference("api_keys", "created_by_account_id"),
    AccountReference("web_sessions", "account_id"),
    AccountReference("cli_device_enrollments", "approved_by_account_id"),
    AccountReference("cli_devices", "account_id"),
    AccountReference("account_identities", "account_id"),
)

CLAIM_REVIEW_REFERENCES = (AccountReference("creator_alias_claims", "resolved_by_account_id"),)

CREATOR_REFERENCES = (
    AccountReference("build_credits", "creator_id"),
    AccountReference("build_credits", "proposed_creator_id"),
    AccountReference("collection_entries", "creator_id"),
    AccountReference("creators", "merged_into_id"),
)


def _collapse_alias_claims_statement(context: AccountMergeContext) -> Delete:
    absorbed = aliased(CreatorAliasClaimModel, name="absorbed_claim")
    survivor = aliased(CreatorAliasClaimModel, name="survivor_claim")
    duplicate_ids = (
        select(absorbed.id)
        .join(
            survivor,
            and_(
                survivor.account_id == context.survivor,
                survivor.alias_id == absorbed.alias_id,
                survivor.selected_credits == absorbed.selected_credits,
                survivor.status == ClaimStatus.PENDING,
            ),
        )
        .where(absorbed.account_id == context.absorbed, absorbed.status == ClaimStatus.PENDING)
    )
    return delete(CreatorAliasClaimModel).where(CreatorAliasClaimModel.id.in_(duplicate_ids))


async def _merge_claims(session: AsyncSession, context: AccountMergeContext) -> None:
    """Move claims and collapse duplicate pending ones."""
    await move_account_references(session, CLAIM_REVIEW_REFERENCES, context)
    await session.execute(_collapse_alias_claims_statement(context))
    await move_account_references(session, (AccountReference("creator_alias_claims", "account_id"),), context)


async def _merge_creators(session: AsyncSession, context: AccountMergeContext) -> None:
    """Give the survivor everything credited to the absorbed creator, and keep that creator's public ID leading there."""
    accounts = (context.survivor, context.absorbed)
    creators = {
        creator.account_id: creator
        for creator in await session.scalars(
            select(Creator).where(Creator.account_id.in_(accounts)).order_by(Creator.id).with_for_update()
        )
    }
    survivor, absorbed = (creators[account_id] for account_id in accounts)
    for reference in CREATOR_REFERENCES:
        rows = table(reference.table_name, column(reference.column_name))
        creator_id = rows.c[reference.column_name]
        await session.execute(
            update(rows).where(creator_id == absorbed.id).values({reference.column_name: survivor.id})
        )
    absorbed.account_id = None
    absorbed.merged_into_id = survivor.id
    # Only the public ID outlives the account.
    absorbed.display_name = absorbed.bio = absorbed.pronouns = absorbed.avatar_identity_id = None
    absorbed.links = ()
    absorbed.hidden = False
    await session.flush()


async def merge_accounts(session: AsyncSession, context: AccountMergeContext) -> AccountMerge:
    """Lock both accounts in ID order and apply every phase before retiring the absorbed row."""
    locked = (
        await session.scalars(
            select(AccountModel)
            .where(AccountModel.id.in_((context.survivor, context.absorbed)), AccountModel.deleted_at.is_(None))
            .order_by(AccountModel.id)
            .with_for_update()
        )
    ).all()
    by_id = {account.id: account for account in locked}
    survivor = by_id.get(context.survivor)
    absorbed = by_id.get(context.absorbed)
    if survivor is None:
        raise AccountNotFoundError(context.survivor)
    if absorbed is None:
        raise AccountNotFoundError(context.absorbed)

    survivor.revision += 1
    survivor.time_zone = survivor.time_zone or absorbed.time_zone

    # Lock the complete affected aggregate set before different merge phases touch it.
    await session.execute(
        text("""
            SELECT id FROM builds WHERE id IN (
                SELECT id FROM builds WHERE submitter_account_id = :absorbed
                UNION SELECT c.build_id FROM credit_creators() c WHERE c.account_id = :absorbed
                UNION SELECT build_id FROM build_schematics WHERE rights_attested_by_account_id = :absorbed
            ) ORDER BY id FOR UPDATE
        """),
        context.parameters,
    )
    await session.execute(
        text("""
            INSERT INTO build_favourites (account_id, build_id, created_at)
            SELECT :survivor, build_id, created_at FROM build_favourites WHERE account_id = :absorbed
            ON CONFLICT (account_id, build_id) DO UPDATE
            SET created_at = least(build_favourites.created_at, excluded.created_at)
        """),
        context.parameters,
    )
    # The survivor's filter wins a shared name, and its default stays the default.
    await session.execute(
        text("""
            DELETE FROM saved_filters AS absorbed USING saved_filters AS kept
            WHERE absorbed.account_id = :absorbed AND kept.account_id = :survivor
                AND kept.listing = absorbed.listing AND kept.name = absorbed.name
        """),
        context.parameters,
    )
    await session.execute(
        text("""
            UPDATE saved_filters AS moved SET account_id = :survivor, is_default = is_default AND NOT EXISTS (
                SELECT FROM saved_filters AS kept
                WHERE kept.account_id = :survivor AND kept.listing = moved.listing AND kept.is_default
            )
            WHERE account_id = :absorbed
        """),
        context.parameters,
    )
    await merge_submissions(session, context)
    await move_account_references(session, IDENTITY_PROFILE_REFERENCES, context)
    await _merge_claims(session, context)
    await _merge_creators(session, context)
    await merge_voting(session, context)
    await merge_account_notifications(session, survivor=context.survivor, absorbed=context.absorbed)
    await merge_permissions(session, context)
    await move_account_references(
        session,
        (AccountReference("runtime_setting_changes", "actor_account_id"),),
        context,
    )
    result = AccountMerge(
        surviving_account_id=context.survivor,
        absorbed_account_id=context.absorbed,
        surviving_public_account_id=survivor.public_account_id,
        redirected_public_account_id=absorbed.public_account_id,
    )
    await session.delete(absorbed)
    return result
