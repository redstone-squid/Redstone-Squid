"""Permission-specific conflict policy inside the account merge transaction."""

from collections import defaultdict
from collections.abc import Callable, Sequence

from sqlalchemy import column, select, table, update
from sqlalchemy.ext.asyncio import AsyncSession
from whenever import Instant

from squid.core.permissions.domain import Effect
from squid.core.permissions.models import PermissionGrant, PermissionRoleAssignment
from squid.core.persistence.account_merge import AccountMergeContext, AccountReference, move_account_references

PERMISSION_PROVENANCE_REFERENCES = (
    AccountReference("permission_roles", "created_by_account_id"),
    AccountReference("permission_role_patterns", "added_by_account_id"),
    AccountReference("permission_role_includes", "added_by_account_id"),
    AccountReference("permission_grants", "granted_by_account_id"),
    AccountReference("permission_role_assignments", "granted_by_account_id"),
    AccountReference("permission_audit_log", "actor_account_id"),
)


def _expiry(row: PermissionGrant | PermissionRoleAssignment) -> Instant:
    return row.expires_at or Instant.MAX


def _strictest_grant(grants: Sequence[PermissionGrant]) -> PermissionGrant:
    """Pick the most restrictive grant, lasting as long as any of them denies."""
    strictest = min(grants, key=lambda grant: grant.effect)
    if strictest.effect != Effect.ALLOW:
        grants = [grant for grant in grants if grant.effect != Effect.ALLOW]
    strictest.expires_at = max(grants, key=_expiry).expires_at
    return strictest


def _longest_assignment(assignments: Sequence[PermissionRoleAssignment]) -> PermissionRoleAssignment:
    return max(assignments, key=_expiry)


async def _merge_rows[Row: (PermissionGrant, PermissionRoleAssignment)](
    session: AsyncSession,
    model: type[Row],
    context: AccountMergeContext,
    *,
    key: Callable[[Row], object],
    choose: Callable[[Sequence[Row]], Row],
) -> None:
    """Move the absorbed account's rows, keeping the chosen one where both accounts have the same `key`.

    `choose` sees the survivor's row first, and never a row that expired beside one still in force.
    """
    rows = await session.scalars(
        select(model)
        .where(model.subject_account_id.in_((context.survivor, context.absorbed)))
        .order_by(model.subject_account_id != context.survivor)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    matching: dict[object, list[Row]] = defaultdict(list)
    for row in rows:
        matching[key(row)].append(row)
    now = Instant.now()
    kept = []
    for group in matching.values():
        chosen = choose([row for row in group if _expiry(row) > now] or group)
        kept.append(chosen)
        for row in group:
            if row is not chosen:
                await session.delete(row)
    # The unique index allows the survivor one row per key, so delete before moving.
    await session.flush()
    for row in kept:
        row.subject_account_id = context.survivor
    await session.flush()


async def merge_permissions(session: AsyncSession, context: AccountMergeContext) -> None:
    """Move account references and combine duplicate grants and role assignments.

    Rows that expired give way to rows in force. Between grants for the same pattern
    and scope, the more restrictive effect wins (forbid, then deny, then allow) and
    lasts until the later expiry among the restrictive grants, so merging cannot
    shorten a restriction. Between assignments of the same role, the longer one wins.
    The caller owns the transaction.
    """
    await move_account_references(session, PERMISSION_PROVENANCE_REFERENCES, context)
    await _merge_rows(
        session,
        PermissionGrant,
        context,
        key=lambda grant: (grant.pattern, grant.scope_guild_id),
        choose=_strictest_grant,
    )
    await _merge_rows(
        session,
        PermissionRoleAssignment,
        context,
        key=lambda assignment: (assignment.role_id, assignment.scope_guild_id),
        choose=_longest_assignment,
    )
    audit = table("permission_audit_log", column("subject_kind"), column("subject_id"))
    await session.execute(
        update(audit)
        .where(audit.c.subject_kind == "account", audit.c.subject_id == context.absorbed)
        .values(subject_id=context.survivor)
    )
