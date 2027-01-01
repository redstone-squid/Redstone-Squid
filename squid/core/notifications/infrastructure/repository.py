"""PostgreSQL notification persistence and domain-event materialization."""

from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from decimal import Decimal
from typing import Any, Self
from typing import cast as type_cast
from uuid import UUID

from pydantic import TypeAdapter
from sqlalchemy import (
    BigInteger,
    ColumnElement,
    Select,
    String,
    and_,
    any_,
    case,
    cast,
    delete,
    exists,
    func,
    literal,
    or_,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import ARRAY, insert
from sqlalchemy.ext.asyncio import AsyncSession

from squid.core.accounts.domain import IdentityProvider
from squid.core.accounts.infrastructure.attribution import attributed_credits
from squid.core.accounts.infrastructure.names import account_names
from squid.core.accounts.models import Account, AccountIdentity, AliasClaim, CreatorAlias
from squid.core.builds.domain import BuildStatus
from squid.core.builds.infrastructure.repository import PostgresBuildRepository
from squid.core.builds.models import Build
from squid.core.catalogue.domain.titles import CatalogueName, FormattedTitle, StoredTitleTerm
from squid.core.conversations.domain import EntryKind, EventKind, Subject
from squid.core.conversations.infrastructure import PostgresConversations
from squid.core.conversations.models import ConversationEntry
from squid.core.events.models import DomainEvent
from squid.core.notifications.domain import (
    ALL_INBOX_ITEMS,
    STAFF_KINDS,
    InboxListFilters,
    InboxVisibility,
    NotificationCandidate,
    NotificationKind,
    NotificationPreferences,
    NotificationSource,
    NotifiedBuild,
    NotifiedEntry,
    PendingNotificationDelivery,
    RecordSubscriptionFilter,
    SubscriptionKind,
    SubscriptionTarget,
)
from squid.core.notifications.models import (
    InboxNotification,
    NotificationDeliveryRecord,
    NotificationProfile,
    NotificationSubscription,
)
from squid.core.pagination import Page, PageSelector
from squid.core.permissions.domain import BuiltinRoleKeys
from squid.core.permissions.models import PermissionRole, PermissionRoleAssignment
from squid.core.persistence.paging import KeysetOrder
from squid.core.persistence.queue import ClaimedRowQueue, QueueSpec
from squid.core.records.domain.categories import CategoryIdentity
from squid.core.records.domain.events import FrontierGain, RecordAliasChanged
from squid.core.records.domain.holdings import headline_records
from squid.core.records.domain.models import RecordCriterion, RecordVersionShortcut
from squid.core.records.infrastructure.reads import Record, RecordCategory, RecordTitle, RecordVersionAlias
from squid.core.search.domain import SearchRequest, SearchScope
from squid.core.search.infrastructure.projection import SearchProjectionLoader, SearchProjectionRepository
from squid.core.search.infrastructure.repository import PostgresSearchBackend
from squid.core.submissions.application.reviews import SubmissionStatus
from squid.core.submissions.domain import DraftStatus
from squid.core.submissions.models.entities import SubmissionDraft, SubmissionDraftEditor
from squid.core.submissions.models.reviews import BuildSubmission
from squid.core.tags.models import TagAssignment, TagDefinition
from squid.core.tags.official import OFFICIAL_TAGS
from squid.core.versions.domain import Edition
from squid.core.versions.models import Version


def _durable_staff_notification_role_ids():
    """Select the built-in role used to find staff notification recipients.

    Background delivery uses direct global-admin account assignments because it has
    no guild, Discord-role, or request-owner context. Request-time inbox visibility
    separately checks build.submission.view_pending; that permission alone does not
    subscribe an account to staff notifications.
    """
    return select(PermissionRole.id).where(PermissionRole.builtin_key == BuiltinRoleKeys.GLOBAL_ADMIN.value)


def _is_durable_staff_notification_recipient(account_column):
    return exists().where(
        PermissionRoleAssignment.subject_account_id == account_column,
        PermissionRoleAssignment.role_id.in_(_durable_staff_notification_role_ids()),
        PermissionRoleAssignment.scope_guild_id.is_(None),
        or_(
            PermissionRoleAssignment.expires_at.is_(None),
            PermissionRoleAssignment.expires_at > func.now(),
        ),
    )


def _most_recent_discord_identity_id(account_column):
    """Select the newest verified Discord identity, with persistence order breaking ties."""
    return (
        select(AccountIdentity.id)
        .where(
            AccountIdentity.account_id == account_column,
            AccountIdentity.provider == IdentityProvider.DISCORD,
        )
        .order_by(AccountIdentity.verified_at.desc(), AccountIdentity.id.desc())
        .limit(1)
        .correlate(NotificationDeliveryRecord)
        .scalar_subquery()
    )


def _sendable() -> ColumnElement[bool]:
    """Match unsent DMs whose recipient accepts DMs, has a Discord identity and may read the message.

    These checks run at claim time, so unlinking Discord or losing staff access
    stops pending DMs. Rows that fail them are not counted as ready work.
    """
    recipient = NotificationDeliveryRecord.account_id
    return and_(
        NotificationDeliveryRecord.sent_at.is_(None),
        exists().where(
            NotificationProfile.account_id == recipient,
            NotificationProfile.dm_enabled.is_(True),
            NotificationProfile.dm_suspended_at.is_(None),
        ),
        exists().where(AccountIdentity.account_id == recipient, AccountIdentity.provider == IdentityProvider.DISCORD),
        exists().where(
            InboxNotification.id == NotificationDeliveryRecord.notification_id,
            or_(
                InboxNotification.kind.not_in(STAFF_KINDS),
                _is_durable_staff_notification_recipient(recipient),
            ),
        ),
    )


NOTIFICATION_DELIVERY_QUEUE_SPEC = QueueSpec(
    name="notification_deliveries",
    model=NotificationDeliveryRecord,
    key=(NotificationDeliveryRecord.id,),
    available_at=NotificationDeliveryRecord.available_at,
    claimed_at=NotificationDeliveryRecord.claimed_at,
    claim_token=NotificationDeliveryRecord.claim_token,
    attempts=NotificationDeliveryRecord.attempts,
    last_error=NotificationDeliveryRecord.last_error,
    dead_at=NotificationDeliveryRecord.dead_at,
    # Sent rows stay for account merges to coalesce, but are never claimed again.
    pending=_sendable(),
)


@dataclass(frozen=True, slots=True)
class _RecordGain:
    record_id: int
    build_id: int
    catalogue_name: CatalogueName
    criterion: str
    category: CategoryIdentity
    title_parts: list[StoredTitleTerm] | None = None
    frontier_gains: tuple[FrontierGain, ...] = ()
    version: Version | None = None
    """The scope a link to the record opens: None for all-time, otherwise the newest changed release."""
    version_keys: frozenset[str] = frozenset({"all_time"})
    """Every scope key the change covers, for matching subscriptions."""

    def at(
        self, releases: tuple[int, ...] | None, versions: Mapping[int, Version], aliases: Mapping[int, set[str]]
    ) -> _RecordGain:
        """This record as changed at `releases`, or at all-time when None or none of them exists any more."""
        if releases is None:
            return replace(self, version=None, version_keys=frozenset({"all_time"}))
        keys = {key for id_ in releases for key in (str(id_), *aliases.get(id_, ()))}
        known = [versions[id_] for id_ in releases if id_ in versions]
        newest = max(known, key=lambda version: version.sort_order, default=None)
        return replace(self, version=newest, version_keys=frozenset(keys))

    def merge(self, other: _RecordGain | None) -> _RecordGain:
        """Combine two changes of the same record, linking all-time when either covers it."""
        if other is None:
            return self
        version_keys = self.version_keys | other.version_keys
        known = [version for version in (self.version, other.version) if version is not None]
        return replace(
            self,
            version=None
            if "all_time" in version_keys
            else max(known, key=lambda version: version.sort_order, default=None),
            version_keys=version_keys,
            frontier_gains=tuple(dict.fromkeys((*other.frontier_gains, *self.frontier_gains))),
        )


class PostgresNotificationRepository:
    """Store notification preferences and turn domain events into recipient messages.

    Event-specific queries find candidates: build submitters, creator or record
    subscribers, and staff recipients. Candidates that pass channel
    checks become InboxNotification rows. Those rows also hold the message data
    for DMs, including when web delivery is disabled; NotificationDeliveryRecord
    tracks the separate send attempts.

    Source keys prevent an event retry from inserting the same notification twice.
    DM claims recheck channel preferences and resolve the recipient's
    current Discord identity. A claim token and account-merge generation ensure
    only the current sender can settle an attempt.

    All methods use the database session from NotificationService's unit of work.
    The service commits each operation; this repository does not send messages.
    """

    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session
        self._deliveries = ClaimedRowQueue(NOTIFICATION_DELIVERY_QUEUE_SPEC)

    async def lock_settings(self, account_id: int) -> int:
        session = self._active_session()
        await session.get(Account, account_id, with_for_update=True)
        row = await session.get(NotificationProfile, account_id, with_for_update=True)
        return 0 if row is None else row.revision

    async def advance_settings(self, account_id: int) -> int:
        row = await self._active_session().scalar(
            insert(NotificationProfile)
            .values(account_id=account_id)
            .on_conflict_do_update(
                index_elements=[NotificationProfile.account_id], set_={"revision": NotificationProfile.revision + 1}
            )
            .returning(NotificationProfile)
            .execution_options(populate_existing=True)
        )
        assert row is not None
        return row.revision

    async def subscriptions_for_edit(self, account_id: int, ids: Sequence[int]) -> Sequence[NotificationSubscription]:
        """Include all enabled follows for uniqueness checks and any disabled rows being edited."""
        follow = NotificationSubscription
        return (
            await self._active_session().scalars(
                select(follow).where(follow.account_id == account_id, or_(follow.enabled, follow.id.in_(ids)))
            )
        ).all()

    async def matching_subscription(
        self,
        account_id: int,
        target: SubscriptionTarget,
    ) -> NotificationSubscription | None:
        return await self._active_session().scalar(
            select(NotificationSubscription)
            .where(
                NotificationSubscription.account_id == account_id,
                NotificationSubscription.kind == target.kind,
                NotificationSubscription.creator_id.is_not_distinct_from(target.creator_id),
                NotificationSubscription.record_id.is_not_distinct_from(target.record_id),
                NotificationSubscription.search_query.is_not_distinct_from(target.search_query),
                NotificationSubscription.record_filter.is_not_distinct_from(target.record_filter),
                NotificationSubscription.record_scope.is_not_distinct_from(target.record_scope),
            )
            .order_by(NotificationSubscription.enabled.desc(), NotificationSubscription.id)
            .limit(1)
        )

    async def reserve_subscription_id(self) -> int:
        result = await self._active_session().scalar(
            select(func.nextval(func.pg_get_serial_sequence("notification_subscriptions", "id")))
        )
        assert isinstance(result, int)
        return result

    async def save_subscriptions(
        self, account_id: int, rows: Sequence[NotificationSubscription], *, enabled: bool
    ) -> None:
        """Save follows under the account settings lock held by the edit."""
        session = self._active_session()
        for row in rows:
            row.enabled = enabled
        session.add_all(rows)
        await session.flush()
        if not enabled:
            delivery = NotificationDeliveryRecord
            removed = [row.id for row in rows]
            cancel = delivery.subscription_ids.contained_by(removed)
            follow_id = func.unnest(delivery.subscription_ids).column_valued("follow_id")
            remaining = (
                select(func.coalesce(func.array_agg(follow_id), cast([], ARRAY(BigInteger))))
                .where(follow_id.not_in(removed))
                .correlate(delivery)
                .scalar_subquery()
            )
            await session.execute(
                update(delivery)
                .where(
                    delivery.account_id == account_id,
                    delivery.sent_at.is_(None),
                    delivery.dead_at.is_(None),
                    delivery.subscription_ids.overlap(removed),
                )
                .values(
                    subscription_ids=remaining,
                    dead_at=case((cancel, func.now()), else_=delivery.dead_at),
                    claimed_at=case((cancel, None), else_=delivery.claimed_at),
                    claim_token=case((cancel, None), else_=delivery.claim_token),
                    last_error=case((cancel, "All matching follows were removed"), else_=delivery.last_error),
                )
            )

    async def lock_inbox(
        self, account_id: int, ids: tuple[int, ...], *, visibility: InboxVisibility
    ) -> Sequence[InboxNotification]:
        return (
            await self._active_session().scalars(
                select(InboxNotification)
                .where(InboxNotification.id.in_(ids), *inbox_predicates(account_id, visibility))
                .order_by(InboxNotification.id)
                .with_for_update()
            )
        ).all()

    async def flush_inbox(self) -> None:
        await self._active_session().flush()

    async def get_preferences(self, account_id: int) -> NotificationPreferences:
        session = self._active_session()
        profile = await session.get(NotificationProfile, account_id)
        return _preferences(account_id, profile)

    async def update_preferences(
        self, account_id: int, *, web_enabled: bool, dm_enabled: bool
    ) -> NotificationPreferences | None:
        """Set both channels, creating the profile row on first use.

        Return None when the account does not exist. Enabling
        DMs clears a previous suspension; disabling them terminates pending deliveries.
        """
        session = self._active_session()
        if await session.get(Account, account_id, with_for_update=True) is None:
            return None
        profile = (
            await session.scalars(
                insert(NotificationProfile)
                .values(
                    account_id=account_id,
                    web_enabled=web_enabled,
                    dm_enabled=dm_enabled,
                    dm_suspended_at=None,
                    updated_at=func.now(),
                )
                .on_conflict_do_update(
                    index_elements=[NotificationProfile.account_id],
                    set_={
                        "web_enabled": web_enabled,
                        "dm_enabled": dm_enabled,
                        # Re-enabling DMs clears a suspension; leaving them off preserves it,
                        # so a bounce is not forgotten by an unrelated web-inbox toggle.
                        "dm_suspended_at": None if dm_enabled else NotificationProfile.dm_suspended_at,
                        "dm_locale": NotificationProfile.dm_locale if dm_enabled else None,
                        "updated_at": func.now(),
                        "revision": NotificationProfile.revision + 1,
                    },
                )
                .returning(NotificationProfile)
                .execution_options(populate_existing=True)
            )
        ).one()
        if not dm_enabled:
            await self._cancel_pending_deliveries(session, account_id)
        return _preferences(account_id, profile)

    async def subscription_target_exists(self, target: SubscriptionTarget) -> bool:
        if target.search_query is not None:
            await PostgresSearchBackend(self._active_session).matching_keys(
                SearchRequest(target.search_query, scope=SearchScope.BUILDS)
            )
            return True
        if target.creator_id is not None:
            credits = attributed_credits()
            statement = select(
                exists().where(
                    Account.public_account_id == target.creator_id,
                    credits.c.account_id == Account.id,
                    Build.id == credits.c.build_id,
                    Build.submission_status == BuildStatus.APPROVED,
                )
            )
        elif target.record_id is not None:
            record = exists().where(Record.id == target.record_id)
            scope = target.record_scope
            if scope is not None and scope != RecordVersionShortcut.ALL_TIME:
                # An alias need not target a release yet; a release must exist in the record's edition.
                scope_exists = (
                    exists().where(Version.id == int(scope), Version.edition == Record.edition)
                    if scope.isdigit()
                    else exists().where(RecordVersionAlias.name == scope, RecordVersionAlias.edition == Record.edition)
                )
                record = exists().where(Record.id == target.record_id, scope_exists)
            statement = select(record)
        else:
            return True
        return bool(await self._active_session().scalar(statement))

    async def list_subscriptions(self, account_id: int) -> Sequence[NotificationSubscription]:
        session = self._active_session()
        rows = (
            await session.scalars(
                select(NotificationSubscription)
                .where(
                    NotificationSubscription.account_id == account_id,
                    NotificationSubscription.enabled.is_(True),
                )
                .order_by(NotificationSubscription.created_at, NotificationSubscription.id)
            )
        ).all()
        return tuple(row for row in rows)

    async def subscription_labels(self, subscription_ids: Sequence[int]) -> Mapping[int, tuple[str, Edition | None]]:
        """Name creator follows by a public alias and record follows by the latest record title.

        Each label comes with the record's edition, or None for a creator.
        """
        if not subscription_ids:
            return {}
        latest = (
            select(
                RecordTitle.record_id,
                RecordTitle.inline_name.label("title"),
                RecordTitle.title_parts,
                Record.edition,
            )
            .join(Record, Record.id == RecordTitle.record_id)
            .distinct(RecordTitle.record_id)
            .order_by(RecordTitle.record_id, RecordTitle.id.desc())
            .subquery()
        )
        credits = attributed_credits()
        aliases = (
            select(Account.public_account_id, func.min(credits.c.name).label("name"))
            .join(credits, credits.c.account_id == Account.id)
            .join(Build, Build.id == credits.c.build_id)
            .where(Build.submission_status == BuildStatus.APPROVED)
            .group_by(Account.public_account_id)
            .subquery()
        )
        label = func.coalesce(latest.c.title, aliases.c.name)
        rows = await self._active_session().execute(
            select(NotificationSubscription.id, label, latest.c.title_parts, latest.c.edition, Version.label)
            .outerjoin(Version, cast(Version.id, String) == NotificationSubscription.record_scope)
            .outerjoin(
                latest,
                latest.c.record_id == NotificationSubscription.record_id,
            )
            .outerjoin(
                aliases,
                aliases.c.public_account_id == NotificationSubscription.creator_id,
            )
            .where(NotificationSubscription.id.in_(subscription_ids), label.is_not(None))
        )
        return {
            subscription_id: (
                (FormattedTitle.from_parts(parts).render().inline if parts else name)
                + (f" · {release}" if release else ""),
                type_cast(Edition | None, edition),
            )
            for subscription_id, name, parts, edition, release in rows
        }

    async def tag_names(self, tag_ids: set[int]) -> Mapping[int, str]:
        if not tag_ids:
            return {}
        rows = await self._active_session().execute(
            select(TagDefinition.id, TagDefinition.display_name).where(TagDefinition.id.in_(tag_ids))
        )
        return {tag_id: OFFICIAL_TAGS.label(name) for tag_id, name in rows}

    async def list_inbox(
        self,
        account_id: int,
        *,
        selector: PageSelector,
        page_size: int,
        visibility: InboxVisibility,
        filters: InboxListFilters = ALL_INBOX_ITEMS,
    ) -> Page[InboxNotification]:
        """List one newest-first page of web-visible inbox items."""
        statement = _inbox_filter(
            select(InboxNotification), account_id=account_id, visibility=visibility, unread_only=filters.unread_only
        )
        order = KeysetOrder("newest", InboxNotification.id, InboxNotification.id, descending=True)
        return await order.page(self._active_session(), statement, selector, page_size=page_size)

    async def count_inbox(self, account_id: int, *, visibility: InboxVisibility, unread_only: bool = False) -> int:
        """Count web-visible inbox items, mirroring the visibility rules of `list_inbox`."""
        session = self._active_session()
        statement = _inbox_filter(
            select(func.count()).select_from(InboxNotification),
            account_id=account_id,
            visibility=visibility,
            unread_only=unread_only,
        )
        return await session.scalar(statement) or 0

    async def dismiss(self, account_id: int, notification_id: int, *, visibility: InboxVisibility) -> None:
        await self._active_session().execute(
            update(InboxNotification)
            .where(InboxNotification.id == notification_id, *inbox_predicates(account_id, visibility))
            .values(web_visible=False, revision=InboxNotification.revision + 1)
        )

    async def unread_ids(
        self, account_id: int, *, visibility: InboxVisibility, through_id: int | None
    ) -> Sequence[int]:
        statement = _inbox_filter(
            select(InboxNotification.id), account_id=account_id, visibility=visibility, unread_only=True
        )
        if through_id is not None:
            statement = statement.where(InboxNotification.id <= through_id)
        return (await self._active_session().scalars(statement.order_by(InboxNotification.id))).all()

    # Create notifications from events and expire retained notifications.

    async def materialize(self, event: DomainEvent) -> None:
        session = self._active_session()
        if event.event_type == "build.submitted":
            await self._materialize_staff_submission(session, event)
        elif event.event_type in {"build.confirmed", "build.denied"}:
            await self._materialize_build_outcome(session, event)
        elif event.event_type == RecordAliasChanged.event_type:
            await self._materialize_transition(session, event)
        elif event.event_type == "record_run.published":
            await self._materialize_record_changes(session, event)
        elif event.event_type == "credit_claim.resolved":
            row = (
                await session.execute(
                    select(AliasClaim, CreatorAlias.name)
                    .join(CreatorAlias, CreatorAlias.id == AliasClaim.alias_id)
                    .where(AliasClaim.id == event.aggregate_id, AliasClaim.resolved_at.is_not(None))
                )
            ).one_or_none()
            if row:
                claim, name = row
                kind = NotificationKind.CLAIM_RESOLVED
                await self._insert_candidates(
                    session,
                    event=event,
                    candidates=(
                        NotificationCandidate(
                            account_id=claim.account_id,
                            kind=kind,
                            source_key=NotificationSource(event.id, kind).key_for(claim.account_id),
                            payload={
                                "claim": {
                                    "id": claim.id,
                                    "name": name,
                                    "approved": len(claim.approved_credit_ids),
                                    "total": len(claim.selected_credits),
                                }
                            },
                        ),
                    ),
                )
        elif event.event_type == "submission_draft.editor_added":
            await self._materialize_draft_shared(session, event)
        elif event.event_type == "conversation.entry_added":
            await self._materialize_case_entry(session, event)

    async def cleanup(self, *, retention_days: int) -> int:
        session = self._active_session()
        cutoff = func.now() - func.make_interval(0, 0, 0, retention_days)
        removed_rows = (
            delete(InboxNotification)
            .where(InboxNotification.created_at < cutoff)
            .returning(InboxNotification.id)
            .cte("removed_notifications")
        )
        removed = await session.scalar(select(func.count()).select_from(removed_rows))
        return removed or 0

    async def record_dm_locale(self, discord_id: int, locale: str) -> None:
        account_id = (
            select(AccountIdentity.account_id)
            .where(AccountIdentity.provider == IdentityProvider.DISCORD, AccountIdentity.subject == str(discord_id))
            .scalar_subquery()
        )
        await self._active_session().execute(
            update(NotificationProfile)
            .where(
                NotificationProfile.account_id == account_id,
                NotificationProfile.dm_enabled,
                NotificationProfile.dm_locale.is_distinct_from(locale),
            )
            .values(dm_locale=locale)
        )

    # DM claims reserve work; completion and failure apply only to the current claim.

    async def claim_deliveries(self, *, limit: int) -> Sequence[PendingNotificationDelivery]:
        session = self._active_session()
        rows = await self._deliveries.claim(limit=limit, session=session)
        if not rows:
            return ()
        # Read the address after claiming so a relinked account gets its new identity.
        details = {
            delivery_id: (int(subject), locale, kind, dict(payload))
            for delivery_id, subject, locale, kind, payload in await session.execute(
                select(
                    NotificationDeliveryRecord.id,
                    AccountIdentity.subject,
                    NotificationProfile.dm_locale,
                    InboxNotification.kind,
                    InboxNotification.payload,
                )
                .join(InboxNotification, InboxNotification.id == NotificationDeliveryRecord.notification_id)
                .join(
                    AccountIdentity,
                    AccountIdentity.id == _most_recent_discord_identity_id(NotificationDeliveryRecord.account_id),
                )
                .outerjoin(NotificationProfile, NotificationProfile.account_id == NotificationDeliveryRecord.account_id)
                .where(NotificationDeliveryRecord.id.in_([row.id for row in rows]))
            )
        }
        return tuple(
            PendingNotificationDelivery(
                id=row.id,
                generation=row.generation,
                discord_id=discord_id,
                nonce=row.nonce,
                claim_token=self._deliveries.token_of(row),
                attempts=row.attempts,
                kind=kind,
                payload=payload,
                dm_locale=dm_locale,
            )
            for row in rows
            # An identity unlinked since the claim leaves its row to expire and be rechecked.
            if (detail := details.get(row.id)) is not None
            for discord_id, dm_locale, kind, payload in [detail]
        )

    async def complete_delivery(self, delivery: PendingNotificationDelivery) -> bool:
        outcome = await self._deliveries.complete(
            _delivery_identity(delivery),
            delivery.claim_token,
            values={"sent_at": func.now(), "last_error": None},
            session=self._active_session(),
        )
        return outcome.applied

    async def fail_delivery(self, delivery: PendingNotificationDelivery, error: str, *, max_attempts: int) -> bool:
        outcome = await self._deliveries.fail(
            _delivery_identity(delivery),
            delivery.claim_token,
            attempts=delivery.attempts,
            error=error,
            max_attempts=max_attempts,
            session=self._active_session(),
        )
        return outcome.dead_lettered

    async def suspend_dm(self, delivery: PendingNotificationDelivery, error: str) -> bool:
        session = self._active_session()
        # Settings changes lock the account before delivery rows. Follow that order,
        # then recheck the claim: an account merge may have moved it while we waited.
        account_id = await session.scalar(
            select(NotificationDeliveryRecord.account_id).where(
                *_delivery_identity(delivery), self._deliveries.held_by(delivery.claim_token)
            )
        )
        if account_id is None:
            return False
        await self.lock_settings(account_id)
        outcome = await self._deliveries.fail(
            _delivery_identity(delivery),
            delivery.claim_token,
            attempts=delivery.attempts,
            error=error,
            max_attempts=None,
            terminal=True,
            session=session,
        )
        if not outcome.applied:
            return False
        await session.execute(
            update(NotificationProfile)
            .where(NotificationProfile.account_id == account_id)
            .values(
                dm_enabled=False,
                dm_suspended_at=func.now(),
                dm_locale=None,
                updated_at=func.now(),
                revision=NotificationProfile.revision + 1,
            )
        )
        return True

    @staticmethod
    async def _cancel_pending_deliveries(session: AsyncSession, account_id: int) -> None:
        await session.execute(
            update(NotificationDeliveryRecord)
            .where(
                NotificationDeliveryRecord.account_id == account_id,
                NotificationDeliveryRecord.sent_at.is_(None),
                NotificationDeliveryRecord.dead_at.is_(None),
            )
            .values(
                dead_at=func.now(),
                claimed_at=None,
                claim_token=None,
                last_error="DM notifications disabled by the recipient",
            )
        )

    # Recipient selection for each supported event, followed by shared preference checks.

    @staticmethod
    async def _submission_link(session: AsyncSession, build_id: int) -> dict[str, str]:
        identifier = await session.scalar(
            select(BuildSubmission.id).where(
                BuildSubmission.build_id == build_id, BuildSubmission.edit_vote_id.is_(None)
            )
        )
        return {"submission_id": str(identifier)} if identifier is not None else {}

    @staticmethod
    async def _is_withdrawn(session: AsyncSession, build_id: int) -> bool:
        """Whether the submitter withdrew the build, which rejects it without telling anyone."""
        decision = await session.scalar(
            select(BuildSubmission.decision).where(
                BuildSubmission.build_id == build_id, BuildSubmission.edit_vote_id.is_(None)
            )
        )
        return decision == SubmissionStatus.CANCELLED

    async def _materialize_case_entry(self, session: AsyncSession, event: DomainEvent) -> None:
        """Send staff's messages and decisions to participants, and participants' messages to staff.

        Decisions on a build's own review reach its maintainers as build outcomes instead. Staff
        get no DM, and each reply hides the conversation's earlier ones from their inbox.
        """
        found = await PostgresConversations(self._active_session).entry(type_cast(int, event.payload["entry_id"]))
        if found is None:
            return
        case, row = found
        to_staff = row.kind == EntryKind.MESSAGE and not row.from_staff
        if to_staff:
            recipients = set(
                (
                    await session.scalars(
                        select(Account.id).where(_is_durable_staff_notification_recipient(Account.id))
                    )
                ).all()
            )
        elif (
            row.kind == EntryKind.MESSAGE
            or row.event == EventKind.CHANGES_REQUESTED
            or (case.subject.edit_submission_id is not None and row.event in {EventKind.APPROVED, EventKind.REJECTED})
        ):
            recipients = set(case.participants)
        else:
            return
        build = await PostgresBuildRepository(self._active_session).get(case.build_id)
        if build is None:
            return
        kind = NotificationKind.STAFF_CASE_REPLY if to_staff else NotificationKind.CASE_UPDATE
        recipients.discard(row.author_account_id)
        if to_staff:
            # Staff see new activity in the case forum, so their inbox keeps only the latest reply.
            await session.execute(
                update(InboxNotification)
                .where(
                    InboxNotification.kind == NotificationKind.STAFF_CASE_REPLY,
                    InboxNotification.account_id.in_(recipients),
                    InboxNotification.payload["submission_id"].astext == str(case.submission_id),
                    InboxNotification.web_visible.is_(True),
                    # Only earlier replies: a redelivery or a late event must not hide a newer item.
                    InboxNotification.event_id < event.id,
                )
                .values(web_visible=False, revision=InboxNotification.revision + 1)
            )
        payload = {
            "build_id": build.id,
            **NotifiedBuild.snapshot(build),
            "submission_id": str(case.submission_id),
            **await self._notified_entry(session, row, staff=to_staff),
        }
        await self._insert_candidates(
            session,
            event=event,
            candidates=[
                NotificationCandidate(
                    account_id=account_id,
                    kind=kind,
                    source_key=NotificationSource(event.id, kind).key_for(account_id),
                    payload=payload,
                )
                for account_id in sorted(recipients)
            ],
            dm=not to_staff,
        )

    @staticmethod
    async def _notified_entry(session: AsyncSession, row: ConversationEntry, *, staff: bool) -> dict[str, object]:
        """The entry as stored in a payload. Participants never learn who signed as Staff."""
        named = row.author_account_id if staff or not row.signed_as_staff else None
        author = None if named is None else (await account_names(session, {named}, private=staff)).get(named)
        reasons = tuple(str(reason["code"]) for reason in row.reasons)
        return {"entry": asdict(NotifiedEntry(row.event, author, row.body, reasons))}

    async def _materialize_staff_submission(self, session: AsyncSession, event: DomainEvent) -> None:
        build = await PostgresBuildRepository(self._active_session).get(event.aggregate_id)
        if build is None or build.submission_status != BuildStatus.PENDING:
            return
        staff_account_ids = (
            await session.execute(
                select(Account.id).where(_is_durable_staff_notification_recipient(Account.id)).order_by(Account.id)
            )
        ).scalars()
        # Transient models can omit category.
        payload = {
            **await self._submission_link(session, build.id),
            "build_id": build.id,
            **NotifiedBuild.snapshot(build),
            "category": (
                None
                if build.category is None  # pyright: ignore[reportUnnecessaryComparison]
                else str(build.category)
            ),
        }
        await self._insert_candidates(
            session,
            event=event,
            candidates=tuple(
                NotificationCandidate(
                    account_id=account_id,
                    kind=NotificationKind.STAFF_BUILD_SUBMITTED,
                    source_key=NotificationSource(event.id, NotificationKind.STAFF_BUILD_SUBMITTED).key_for(account_id),
                    payload=payload,
                )
                for account_id in staff_account_ids
            ),
        )

    async def _materialize_build_outcome(self, session: AsyncSession, event: DomainEvent) -> None:
        build = await PostgresBuildRepository(self._active_session).get(event.aggregate_id)
        expected_status = BuildStatus.APPROVED if event.event_type == "build.confirmed" else BuildStatus.REJECTED
        if (
            build is None
            or build.submission_status != expected_status
            or not await self._is_latest_outcome(session, event)
            or await self._is_withdrawn(session, build.id)
        ):
            return
        kind = (
            NotificationKind.BUILD_CONFIRMED if event.event_type == "build.confirmed" else NotificationKind.BUILD_DENIED
        )
        # Every maintainer hears the outcome: whoever may edit the build.
        maintainers = set(build.maintainer_account_ids)
        snapshot = NotifiedBuild.snapshot(build)
        payload = {"build_id": build.id, **snapshot, **await self._submission_link(session, build.id)}
        # A staff decision carries its reasons and message; a vote outcome follows a later event, or none.
        decision = await PostgresConversations(self._active_session).latest_event(Subject(build.id))
        if decision is not None and decision.event == (
            EventKind.APPROVED if expected_status is BuildStatus.APPROVED else EventKind.REJECTED
        ):
            payload |= await self._notified_entry(session, decision, staff=False)
        candidates = [
            NotificationCandidate(
                account_id=account_id,
                kind=kind,
                source_key=NotificationSource(event.id, kind).key_for(account_id),
                payload=payload,
            )
            for account_id in sorted(maintainers)
        ]
        if event.event_type != "build.confirmed" or not await self._is_first_confirmation(session, event):
            await self._insert_candidates(session, event=event, candidates=candidates)
            return
        candidates.extend(await self._search_matches(session, event, build.id, snapshot))
        # Followers hear about a build's first confirmation, not every later review outcome.
        public_account_ids = tuple(await self._creator_public_ids(session, build.id))
        if public_account_ids:
            subscriptions = (
                await session.execute(
                    select(NotificationSubscription.account_id, NotificationSubscription.id).where(
                        NotificationSubscription.creator_id.in_(public_account_ids),
                        NotificationSubscription.enabled.is_(True),
                    )
                )
            ).all()
            follows_by_account: dict[int, list[int]] = defaultdict(list)
            for account_id, subscription_id in subscriptions:
                follows_by_account[account_id].append(subscription_id)
            candidates.extend(
                NotificationCandidate(
                    account_id=account_id,
                    kind=NotificationKind.CREATOR_BUILD_CONFIRMED,
                    source_key=NotificationSource(event.id, NotificationKind.CREATOR_BUILD_CONFIRMED).key_for(
                        account_id
                    ),
                    payload={
                        "build_id": build.id,
                        **snapshot,
                        "account_ids": [str(value) for value in public_account_ids],
                    },
                    subscription_ids=tuple(sorted(follows)),
                )
                for account_id, follows in follows_by_account.items()
            )
        await self._insert_candidates(session, event=event, candidates=candidates)

    async def _search_matches(
        self, session: AsyncSession, event: DomainEvent, build_id: int, snapshot: dict[str, object]
    ) -> list[NotificationCandidate]:
        subscriptions = await session.execute(
            select(
                NotificationSubscription.search_query, NotificationSubscription.account_id, NotificationSubscription.id
            )
            .join(NotificationProfile, NotificationProfile.account_id == NotificationSubscription.account_id)
            .where(
                or_(NotificationProfile.dm_enabled, NotificationProfile.web_enabled),
                NotificationSubscription.enabled,
                NotificationSubscription.search_query.is_not(None),
                NotificationSubscription.created_at <= event.occurred_at,
            )
        )
        searches: dict[str, list[tuple[int, int]]] = defaultdict(list)
        for query, account, subscription in subscriptions:
            if query:
                searches[query].append((account, subscription))
        if not searches:
            return []
        # Approval and projection processing are independent jobs. Match the approved snapshot even if indexing is behind.
        projection = await SearchProjectionLoader(session).load("build", str(build_id))
        if projection is None:
            return []
        await SearchProjectionRepository(session).replace(projection)
        backend = PostgresSearchBackend(self._active_session)
        by_account: dict[int, list[int]] = defaultdict(list)
        for query in await backend.matching_searches(build_id, tuple(searches)):
            for account, subscription in searches[query]:
                by_account[account].append(subscription)
        kind = NotificationKind.SEARCH_MATCH
        return [
            NotificationCandidate(
                account_id=account,
                kind=kind,
                source_key=NotificationSource(event.id, kind).key_for(account),
                payload={"build_id": build_id, **snapshot},
                subscription_ids=tuple(sorted(ids)),
            )
            for account, ids in by_account.items()
        ]

    async def _materialize_draft_shared(self, session: AsyncSession, event: DomainEvent) -> None:
        """Tell an invited editor about the draft, unless the invitation no longer stands."""
        draft_id = UUID(str(event.payload["draft_id"]))
        account_id = event.aggregate_id
        draft = await session.scalar(
            select(SubmissionDraft).where(
                SubmissionDraft.id == draft_id,
                SubmissionDraft.status.in_((DraftStatus.EDITING, DraftStatus.NEEDS_ATTENTION)),
                exists().where(
                    SubmissionDraftEditor.draft_id == draft_id, SubmissionDraftEditor.account_id == account_id
                ),
            )
        )
        if draft is None:
            return
        title = draft.answers.get("display_name")
        kind = NotificationKind.DRAFT_SHARED
        await self._insert_candidates(
            session,
            event=event,
            candidates=(
                NotificationCandidate(
                    account_id=account_id,
                    kind=kind,
                    source_key=NotificationSource(event.id, kind).key_for(account_id),
                    payload={
                        "draft_id": str(draft_id),
                        "draft_title": title.strip() if isinstance(title, str) and title.strip() else None,
                    },
                ),
            ),
        )

    async def _materialize_transition(self, session: AsyncSession, event: DomainEvent) -> None:
        change = TypeAdapter(RecordAliasChanged).validate_python(event.payload)
        follows = await session.scalars(
            select(NotificationSubscription)
            .where(
                NotificationSubscription.enabled,
                NotificationSubscription.created_at <= event.occurred_at,
                NotificationSubscription.record_scope == change.alias,
                NotificationSubscription.record_id == any_(literal(change.record_ids, type_=ARRAY(BigInteger))),
            )
            .order_by(NotificationSubscription.record_id)
        )
        recipients: dict[int, dict[int, int]] = defaultdict(dict)
        for follow in follows:
            if follow.record_id is not None:
                recipients[follow.account_id][follow.record_id] = follow.id
        if not recipients:
            return
        facts = await self._record_facts(session, {id_ for records in recipients.values() for id_ in records})
        kind = NotificationKind.RECORD_ALIAS_CHANGED
        if not facts:
            return
        transition = {
            "edition": next(iter(facts.values())).category.edition,
            "alias": change.alias,
            "previous": change.previous,
            "current": change.current,
        }
        candidates = []
        for account, records in recipients.items():
            entries = [
                {**_record_entry(facts[id_]), "version_id": change.aggregate_id} for id_ in records if id_ in facts
            ]
            if entries:
                candidates.append(
                    NotificationCandidate(
                        account_id=account,
                        kind=kind,
                        source_key=NotificationSource(event.id, kind).key_for(account),
                        payload={"transition": transition, "records": entries},
                        subscription_ids=tuple(records.values()),
                    )
                )
        await self._insert_candidates(session, event=event, candidates=candidates)

    async def _materialize_record_changes(self, session: AsyncSession, event: DomainEvent) -> None:
        """Tell followers about records builds gained, and about records that retired.

        Gains produce one message per recipient and build, listing the records that build
        gained, including revived ones, except those a broader gained record implies: a
        follower of an implied record is told of the broader one. Retirements produce one message
        per recipient listing the followed records that lost their last competitor.
        """
        # A baseline establishes existing holders; it does not represent newly won records.
        if event.payload.get("baseline") is True:
            return
        changes = _record_changes(event.payload)
        records = await self._record_facts(session, {change.record_id for change in changes})
        release_ids = {id_ for change in changes for id_ in change.releases or ()}
        versions: dict[int, Version] = {}
        if release_ids:
            versions = {
                version.id: version
                for version in await session.scalars(select(Version).where(Version.id.in_(release_ids)))
            }
        aliases = await _release_aliases(session, release_ids, event)
        gains: dict[int, dict[int, _RecordGain]] = defaultdict(dict)
        gained_scopes: dict[int, list[tuple[int, str, CategoryIdentity, int | None]]] = defaultdict(list)
        retired: dict[int, tuple[_RecordGain, tuple[int, ...]]] = {}
        for change in changes:
            facts = records.get(change.record_id)
            if facts is None:
                continue
            scoped = facts.at(change.releases, versions, aliases)
            if change.kind == "retired":
                before, previous = retired.get(change.record_id, (None, ()))
                retired[change.record_id] = (
                    scoped.merge(before),
                    tuple(dict.fromkeys((*previous, *change.previous_holder_ids))),
                )
                continue
            if facts.criterion == RecordCriterion.FRONTIER:
                by_build: dict[int, list[FrontierGain]] = defaultdict(list)
                for gain in change.frontier_gains:
                    by_build[gain.build_id].append(gain)
                gained = {
                    build_id: replace(scoped, frontier_gains=tuple(points)) for build_id, points in by_build.items()
                }
            else:
                gained = {
                    build_id: scoped for build_id in change.holder_ids if build_id not in change.previous_holder_ids
                }
            for build_id, gain in gained.items():
                gained = gains[build_id]
                gained[change.record_id] = replace(gain, build_id=build_id).merge(gained.get(change.record_id))
                gained_scopes[build_id].extend(
                    (change.record_id, facts.criterion, facts.category, scope) for scope in (change.releases or (None,))
                )
        grouped = {build_id: tuple(gained.values()) for build_id, gained in gains.items()}
        if not grouped and not retired:
            return
        retirements = list(retired.values())
        affected = set(grouped)
        affected.update(build_id for _, previous in retirements for build_id in previous)
        filters = await _RecordFilters.load(session, affected)
        recipients_by_build = await self._record_gain_recipients(session, grouped, filters)
        candidates: list[NotificationCandidate] = []
        holders = await PostgresBuildRepository(self._active_session).get_many(sorted(recipients_by_build))
        snapshots = {
            build.id: NotifiedBuild.snapshot(build)
            for build in holders
            if build.submission_status == BuildStatus.APPROVED
        }
        for build_id in recipients_by_build:
            headlines = sorted(
                headline_records(gained_scopes[build_id]),
                key=lambda record_id: (len(records[record_id].category.restriction_ids), record_id),
            )
            payload: dict[str, object] = {
                "build_id": build_id,
                "records": [_record_entry(gains[build_id][record_id]) for record_id in headlines],
            }
            if build_id in snapshots:
                payload.update(snapshots[build_id])
            candidates.extend(
                NotificationCandidate(
                    account_id=account_id,
                    kind=NotificationKind.RECORD_GAINED,
                    source_key=NotificationSource(event.id, NotificationKind.RECORD_GAINED, build_id).key_for(
                        account_id
                    ),
                    payload=payload,
                    subscription_ids=None if follows is None else tuple(sorted(follows)),
                )
                for account_id, follows in recipients_by_build[build_id].items()
            )
        retired_recipients = await self._retirement_recipients(session, retirements, filters)
        for account_id, (follows, followed) in retired_recipients.items():
            candidates.append(
                NotificationCandidate(
                    account_id=account_id,
                    kind=NotificationKind.RECORD_RETIRED,
                    source_key=NotificationSource(event.id, NotificationKind.RECORD_RETIRED).key_for(account_id),
                    payload={"records": [_record_entry(record) for record in followed]},
                    subscription_ids=tuple(sorted(follows)),
                )
            )
        await self._insert_candidates(session, event=event, candidates=candidates)

    @staticmethod
    async def _record_facts(session: AsyncSession, record_ids: set[int]) -> dict[int, _RecordGain]:
        """Name each record by its newest title, and give its category.

        Scopes and `build_id` are filled in per change.
        """
        if not record_ids:
            return {}
        rows = await session.execute(
            select(Record, RecordTitle, RecordCategory)
            .join(RecordCategory, RecordCategory.id == Record.category_id)
            .join(RecordTitle, RecordTitle.id == RecordTitle.latest_id(Record.id))
            .where(Record.id.in_(record_ids))
        )
        facts: dict[int, _RecordGain] = {}
        for record, title, category in rows:
            facts[record.id] = _RecordGain(
                record.id,
                0,
                title.source_name,
                record.criterion,
                category.identity,
                title.title_parts,
            )
        return facts

    async def _retirement_recipients(
        self, session: AsyncSession, retired: Sequence[tuple[_RecordGain, tuple[int, ...]]], filters: _RecordFilters
    ) -> dict[int, tuple[set[int], list[_RecordGain]]]:
        """Collect each follower of a retired record, with the follows and records that matched.

        A filter's tag predicates are checked against the record's former holders.
        """
        recipients: dict[int, tuple[set[int], list[_RecordGain]]] = {}
        if not retired:
            return recipients

        def add(account_id: int, subscription_id: int, record: _RecordGain) -> None:
            follows, records = recipients.setdefault(account_id, (set(), []))
            follows.add(subscription_id)
            if record not in records:
                records.append(record)

        by_id = {record.record_id: record for record, _previous in retired}
        exact = await session.execute(
            select(
                NotificationSubscription.account_id,
                NotificationSubscription.record_id,
                NotificationSubscription.record_scope,
                NotificationSubscription.id,
            ).where(
                NotificationSubscription.record_id.in_(by_id),
                NotificationSubscription.enabled.is_(True),
            )
        )
        for account_id, record_id, scope, subscription_id in exact:
            if record_id is not None and scope in by_id[record_id].version_keys:
                add(account_id, subscription_id, by_id[record_id])
        for account_id, criteria, subscription_id in filters.subscriptions:
            for record, previous in retired:
                if any(filters.matches(criteria, record, build_id) for build_id in previous):
                    add(account_id, subscription_id, record)
        return recipients

    async def _insert_candidates(
        self,
        session: AsyncSession,
        *,
        event: DomainEvent,
        candidates: Sequence[NotificationCandidate],
        dm: bool = True,
    ) -> None:
        if not candidates:
            return
        account_ids = {candidate.account_id for candidate in candidates}
        follow_ids = {follow_id for candidate in candidates for follow_id in candidate.subscription_ids or ()}
        if follow_ids:
            # Serialize queue insertion with settings edits, then recheck the matches
            # found before taking the locks.
            await session.execute(
                select(Account.id).where(Account.id.in_(account_ids)).order_by(Account.id).with_for_update()
            )
            subscriptions = await session.execute(
                select(NotificationSubscription.account_id, NotificationSubscription.id).where(
                    NotificationSubscription.id.in_(follow_ids), NotificationSubscription.enabled.is_(True)
                )
            )
            active_follows = {(account_id, follow_id) for account_id, follow_id in subscriptions}
            candidates = [
                candidate
                if candidate.subscription_ids is None
                else replace(
                    candidate,
                    subscription_ids=tuple(
                        follow_id
                        for follow_id in candidate.subscription_ids
                        if (candidate.account_id, follow_id) in active_follows
                    ),
                )
                for candidate in candidates
            ]
        candidates = [candidate for candidate in candidates if candidate.subscription_ids != ()]
        profiles = {
            profile.account_id: profile
            for profile in (
                await session.scalars(
                    select(NotificationProfile)
                    .join(Account, Account.id == NotificationProfile.account_id)
                    .where(
                        NotificationProfile.account_id.in_(account_ids),
                        or_(NotificationProfile.web_enabled.is_(True), NotificationProfile.dm_enabled.is_(True)),
                    )
                )
            ).all()
        }
        values = [
            {
                "account_id": candidate.account_id,
                "event_id": event.id,
                "source_key": candidate.source_key,
                "kind": candidate.kind,
                "payload": dict(candidate.payload),
                "web_visible": profiles[candidate.account_id].web_enabled,
            }
            for candidate in sorted(candidates, key=lambda item: (item.account_id, item.source_key))
            if candidate.account_id in profiles
        ]
        if not values:
            return
        # Keep the original visibility snapshot when replaying an existing source key.
        await session.execute(
            insert(InboxNotification)
            .values(values)
            .on_conflict_do_nothing(index_elements=[InboxNotification.source_key])
        )
        if not dm:
            return
        source_keys = [value["source_key"] for value in values]
        deliverable = (
            select(InboxNotification.id, InboxNotification.account_id)
            .join(NotificationProfile, NotificationProfile.account_id == InboxNotification.account_id)
            .where(
                InboxNotification.source_key.in_(source_keys),
                NotificationProfile.dm_enabled.is_(True),
                NotificationProfile.dm_suspended_at.is_(None),
                exists().where(
                    AccountIdentity.account_id == InboxNotification.account_id,
                    AccountIdentity.provider == IdentityProvider.DISCORD,
                ),
            )
        )
        delivery_columns = ["notification_id", "account_id"]
        tracked = {
            candidate.source_key: literal(
                list(candidate.subscription_ids), NotificationDeliveryRecord.subscription_ids.type
            )
            for candidate in candidates
            if candidate.subscription_ids is not None
        }
        if tracked:
            delivery_columns.append("subscription_ids")
            deliverable = deliverable.add_columns(case(tracked, value=InboxNotification.source_key))
        await session.execute(
            insert(NotificationDeliveryRecord)
            .from_select(
                delivery_columns,
                deliverable,
            )
            .on_conflict_do_nothing(index_elements=[NotificationDeliveryRecord.notification_id])
        )

    @staticmethod
    async def _is_first_confirmation(session: AsyncSession, event: DomainEvent) -> bool:
        previous = await session.scalar(
            select(
                exists().where(
                    DomainEvent.aggregate_kind == "build",
                    DomainEvent.aggregate_id == event.aggregate_id,
                    DomainEvent.event_type == "build.confirmed",
                    DomainEvent.id < event.id,
                )
            )
        )
        return not previous

    @staticmethod
    async def _is_latest_outcome(session: AsyncSession, event: DomainEvent) -> bool:
        latest_id = await session.scalar(
            select(func.max(DomainEvent.id)).where(
                DomainEvent.aggregate_kind == "build",
                DomainEvent.aggregate_id == event.aggregate_id,
                DomainEvent.event_type.in_(("build.confirmed", "build.denied")),
            )
        )
        return latest_id == event.id

    @staticmethod
    async def _creator_public_ids(session: AsyncSession, build_id: int) -> Sequence[UUID]:
        credits = attributed_credits()
        return tuple(
            (
                await session.execute(
                    select(Account.public_account_id)
                    .join(credits, credits.c.account_id == Account.id)
                    .where(credits.c.build_id == build_id)
                    .distinct()
                )
            ).scalars()
        )

    @staticmethod
    async def _record_gain_recipients(
        session: AsyncSession,
        gains: dict[int, tuple[_RecordGain, ...]],
        filters: _RecordFilters,
    ) -> dict[int, dict[int, set[int] | None]]:
        """Collect matching follows per build and recipient, using None for credited creators.

        Matching any gained record qualifies a subscriber. The resulting message
        includes all of that build's gains, even when only one matched the filter.
        """
        build_ids = set(gains)
        recipients: dict[int, dict[int, set[int] | None]] = {build_id: {} for build_id in build_ids}
        if not build_ids:
            return recipients
        credits = func.build_credit_accounts().table_valued("build_id", "position", "account_id", "name", "role")
        creator_rows = (
            await session.execute(
                select(credits.c.build_id, Account.id)
                .select_from(credits)
                .join(Account, Account.id == credits.c.account_id)
                .where(credits.c.build_id.in_(build_ids))
            )
        ).all()
        for build_id, account_id in creator_rows:
            recipients[build_id][account_id] = None
        visible = attributed_credits()
        builds_by_creator: dict[UUID, set[int]] = defaultdict(set)
        for build_id, public_id in await session.execute(
            select(visible.c.build_id, Account.public_account_id)
            .join(Account, Account.id == visible.c.account_id)
            .where(visible.c.build_id.in_(build_ids))
            .distinct()
        ):
            builds_by_creator[public_id].add(build_id)

        builds_by_scope: dict[tuple[int, str], set[int]] = defaultdict(set)
        for build_id, build_gains in gains.items():
            for gain in build_gains:
                for scope in gain.version_keys:
                    builds_by_scope[gain.record_id, scope].add(build_id)

        exact_subscriptions = await session.execute(
            select(
                NotificationSubscription.account_id,
                NotificationSubscription.creator_id,
                NotificationSubscription.record_id,
                NotificationSubscription.record_scope,
                NotificationSubscription.id,
            ).where(
                or_(
                    NotificationSubscription.creator_id.in_(builds_by_creator),
                    NotificationSubscription.record_id.in_({key for key, _ in builds_by_scope}),
                ),
                NotificationSubscription.enabled.is_(True),
            )
        )
        for account_id, creator_id, record_id, scope, subscription_id in exact_subscriptions:
            if creator_id is not None:
                matching = builds_by_creator[creator_id]
            elif record_id is not None and scope is not None:
                matching = builds_by_scope[record_id, scope]
            else:
                continue
            for build_id in matching:
                follows = recipients[build_id].setdefault(account_id, set())
                if follows is not None:
                    follows.add(subscription_id)

        for account_id, criteria, subscription_id in filters.subscriptions:
            for build_id, build_gains in gains.items():
                if any(filters.matches(criteria, gain, build_id) for gain in build_gains):
                    follows = recipients[build_id].setdefault(account_id, set())
                    if follows is not None:
                        follows.add(subscription_id)
        return {key: accounts for key, accounts in recipients.items() if accounts}


@dataclass(frozen=True, slots=True)
class _RecordFilters:
    """Enabled filter subscriptions and their tag values for one record publication."""

    subscriptions: list[tuple[int, RecordSubscriptionFilter, int]]
    tags: dict[int, dict[int, Decimal | str | bool | None]]

    @classmethod
    async def load(cls, session: AsyncSession, build_ids: set[int]) -> Self:
        rows = await session.execute(
            select(
                NotificationSubscription.account_id,
                NotificationSubscription.record_filter,
                NotificationSubscription.id,
            ).where(
                NotificationSubscription.kind == SubscriptionKind.RECORD_FILTER,
                NotificationSubscription.enabled.is_(True),
            )
        )
        subscriptions = [(account, criteria, key) for account, criteria, key in rows if criteria is not None]
        tag_ids = {predicate.tag_id for _, criteria, _ in subscriptions for predicate in criteria.tags}
        tags: dict[int, dict[int, Decimal | str | bool | None]] = defaultdict(dict)
        if tag_ids and build_ids:
            assignments = await session.execute(
                select(
                    TagAssignment.build_id,
                    TagAssignment.tag_id,
                    TagAssignment.numeric_value,
                    TagAssignment.text_value,
                    TagAssignment.boolean_value,
                ).where(TagAssignment.build_id.in_(build_ids), TagAssignment.tag_id.in_(tag_ids))
            )
            for build_id, tag_id, numeric, text_value, boolean in assignments:
                tags[build_id][tag_id] = (
                    numeric if numeric is not None else text_value if text_value is not None else boolean
                )
        return cls(subscriptions, tags)

    def matches(self, criteria: RecordSubscriptionFilter, record: _RecordGain, build_id: int) -> bool:
        return criteria.matches(record.category, record.criterion, record.version_keys, self.tags[build_id])


@dataclass(frozen=True, slots=True)
class _PublishedChange:
    record_id: int
    kind: str
    previous_holder_ids: tuple[int, ...]
    holder_ids: tuple[int, ...]
    frontier_gains: tuple[FrontierGain, ...]
    releases: tuple[int, ...] | None


_frontier_gains = TypeAdapter(tuple[FrontierGain, ...])


def _record_changes(payload: dict[str, object]) -> list[_PublishedChange]:
    """Parse `record_run.published` changes, skipping malformed entries."""
    raw = payload.get("changes")
    changes: list[_PublishedChange] = []
    for entry in raw if isinstance(raw, list) else ():
        if not isinstance(entry, dict) or type(record_id := entry.get("record_id")) is not int:
            continue
        ids = [
            tuple(value for value in values if type(value) is int) if isinstance(values := entry.get(key), list) else ()
            for key in ("previous_holder_ids", "holder_ids", "releases")
        ]
        changes.append(
            _PublishedChange(
                record_id,
                str(entry.get("change")),
                ids[0],
                ids[1],
                _frontier_gains.validate_python(entry.get("frontier_gains", ())),
                None if entry.get("releases") is None else ids[2],
            )
        )
    return changes


async def _release_aliases(session: AsyncSession, release_ids: set[int], event: DomainEvent) -> dict[int, set[str]]:
    """Exclude gains covered by a pending or completed digest, even for delayed deliveries."""
    aliases: dict[int, set[str]] = defaultdict(set)
    if release_ids:
        for version_id, name in await session.execute(
            select(RecordVersionAlias.version_id, RecordVersionAlias.name).where(
                RecordVersionAlias.version_id.in_(release_ids),
                RecordVersionAlias.previous_version_id.is_(None),
                or_(RecordVersionAlias.ready_at.is_(None), RecordVersionAlias.ready_at <= event.occurred_at),
            )
        ):
            if version_id is not None:
                aliases[version_id].add(name)
    return aliases


def _record_entry(record: _RecordGain) -> dict[str, object]:
    return {
        "record_id": record.record_id,
        "catalogue_name": asdict(record.catalogue_name),
        "title_parts": record.title_parts,
        "base_title": record.criterion,
        "build_kind": record.category.kind.value,
        "version_id": None if record.version is None else record.version.id,
        "edition": record.category.edition,
        **({"frontier_gains": [asdict(gain) for gain in record.frontier_gains]} if record.frontier_gains else {}),
    }


def _preferences(account_id: int, profile: NotificationProfile | None) -> NotificationPreferences:
    if profile is None:
        return NotificationPreferences(account_id=account_id)
    return NotificationPreferences(
        account_id=account_id,
        revision=profile.revision,
        web_enabled=profile.web_enabled,
        dm_enabled=profile.dm_enabled,
        dm_suspended_at=profile.dm_suspended_at,
    )


def inbox_predicates(account_id: int, visibility: InboxVisibility) -> tuple[ColumnElement[bool], ...]:
    predicates = (
        InboxNotification.account_id == account_id,
        InboxNotification.web_visible.is_(True),
        exists().where(
            NotificationProfile.account_id == account_id,
            NotificationProfile.web_enabled.is_(True),
            Account.id == NotificationProfile.account_id,
        ),
    )
    if visibility.include_staff:
        return predicates
    return (*predicates, InboxNotification.kind.not_in(STAFF_KINDS))


def _inbox_filter[S: Select[Any]](
    statement: S, *, account_id: int, visibility: InboxVisibility, unread_only: bool = False
) -> S:
    """Apply the visibility rules shared by inbox reads and state transitions."""
    statement = statement.where(*inbox_predicates(account_id, visibility))
    return statement.where(InboxNotification.read_at.is_(None)) if unread_only else statement


def _delivery_identity(delivery: PendingNotificationDelivery) -> tuple[ColumnElement[bool], ...]:
    """Select the claimed row while it still belongs to the same recipient.

    An account merge bumps the generation, so a sender cannot settle a DM that
    was reassigned while it was sending. The queue checks the claim token itself.
    """
    return (
        NotificationDeliveryRecord.id == delivery.id,
        NotificationDeliveryRecord.generation == delivery.generation,
    )
