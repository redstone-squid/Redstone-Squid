"""Account-scoped read queries for the browser session and detail pages."""

from collections.abc import Callable
from typing import cast
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy import case, false, func, null, select, true
from sqlalchemy.ext.asyncio import AsyncSession
from whenever import Instant

from squid.core.accounts.domain import IdentityProvider
from squid.core.accounts.errors import AccountNotFoundError
from squid.core.accounts.models import Account, AccountIdentity
from squid.core.auth.application.viewer import SessionCounts, SessionUser, ViewerBallot
from squid.core.builds.domain import BuildStatus
from squid.core.builds.history_models import BuildHistorySnapshot
from squid.core.builds.infrastructure.queries import PostgresBuildQueries
from squid.core.builds.models import Build
from squid.core.conversations.infrastructure import replied_submission
from squid.core.creators.domain.profiles import CreatorViewer, avatar_url_for
from squid.core.creators.infrastructure.attribution import attributed_credits, creator_public_ids
from squid.core.creators.infrastructure.names import account_names
from squid.core.creators.models import Creator
from squid.core.notifications.domain import InboxVisibility, SubscriptionTarget
from squid.core.notifications.infrastructure.repository import inbox_predicates
from squid.core.notifications.models import InboxNotification, NotificationSubscription
from squid.core.pagination import Page, PageSelector
from squid.core.persistence.paging import KeysetOrder
from squid.core.submissions.application.reviews import (
    ACTIVE_SUBMISSIONS,
    ALL_SUBMISSIONS,
    COMPLETED_SUBMISSIONS,
    PortfolioBuild,
    ReviewedSubmission,
    ReviewReason,
    ReviewView,
    SubmissionDetail,
    SubmissionListFilters,
    SubmissionStatus,
    SubmissionSummary,
    reviewed_submission,
)
from squid.core.submissions.domain.changes import SubmissionChange
from squid.core.submissions.domain.drafts import DraftStatus
from squid.core.submissions.infrastructure.reviews import SOURCE_DELETED
from squid.core.submissions.models.entities import SubmissionDraft
from squid.core.submissions.models.reviews import BuildSubmission
from squid.core.voting.domain import VoteStatus
from squid.core.voting.models import BuildVoteSession, Vote, VoteSession


class PostgresViewerRepository:
    def __init__(self, active_session: Callable[[], AsyncSession]):
        self._active_session = active_session

    async def portfolio(self, account_id: int, selector: PageSelector, page_size: int) -> Page[PortfolioBuild]:
        credits = attributed_credits(viewers=(account_id,))
        own_credits = (credits.c.build_id == Build.id) & (credits.c.account_id == account_id)
        # A build the account submitted without a credit has no roles.
        roles = func.array_remove(func.array_agg(credits.c.role), null())
        rows = (
            select(Build.id, roles)
            .outerjoin(credits, own_credits)
            .where(
                Build.submission_status == BuildStatus.APPROVED,
                (credits.c.account_id == account_id) | (Build.submitter_account_id == account_id),
            )
            .group_by(Build.id)
        )
        session = self._active_session()
        page = await KeysetOrder("credited_builds", Build.id, Build.id, descending=True).page(
            session, rows, selector, page_size=page_size
        )
        summaries = {
            build.id: build
            for build in await PostgresBuildQueries(self._active_session).get_public_summaries(
                [identifier for identifier, _ in page.items]
            )
        }
        return page.with_items(
            PortfolioBuild(
                identifier,
                build.catalogue_name,
                build.given_name,
                tuple(sorted(set(roles))),
                build.status,
                build.details_need_verification,
            )
            for identifier, roles in page.items
            if (build := summaries.get(identifier)) is not None
        )

    @staticmethod
    def _submission_summary(row: BuildSubmission, title: str | None, status: BuildStatus | None) -> SubmissionSummary:
        submitted_title = row.content.get("display_name")
        return SubmissionSummary(
            row.id,
            row.build_id,
            submitted_title if isinstance(submitted_title, str) else title,
            "new_build" if row.edit_vote_id is None else "edit",
            SubmissionStatus(row.decision),
            row.submitted_at.to_stdlib(),
            status == BuildStatus.APPROVED,
            row.decided_revision,
        )

    async def submissions(
        self,
        account_id: int | None,
        selector: PageSelector,
        page_size: int,
        *,
        filters: SubmissionListFilters = ALL_SUBMISSIONS,
    ) -> Page[SubmissionSummary]:
        session = self._active_session()
        where = BuildSubmission.submitter_account_id == account_id if account_id is not None else true()
        if filters.statuses:
            where = where & BuildSubmission.decision.in_(filters.statuses)
        query = (
            select(BuildSubmission, Build.display_name, Build.submission_status)
            .outerjoin(Build, Build.id == BuildSubmission.build_id)
            .where(where)
        )
        page = await KeysetOrder(
            "my_submissions" if account_id is not None else "all_submissions",
            BuildSubmission.submitted_at,
            BuildSubmission.id,
            descending=account_id is not None,
        ).page(session, query, selector, page_size=page_size)
        return page.with_items(self._submission_summary(*row) for row in page.items)

    async def reviewed_submissions(
        self, view: ReviewView, selector: PageSelector, page_size: int, *, replies: bool
    ) -> Page[ReviewedSubmission]:
        # An edit has its own vote. A new build can have several rounds of review.
        voting = (
            select(BuildVoteSession.vote_session_id)
            .join(VoteSession, VoteSession.id == BuildVoteSession.vote_session_id)
            .where(
                VoteSession.status == VoteStatus.OPEN,
                BuildVoteSession.build_id == BuildSubmission.build_id,
                (BuildVoteSession.vote_session_id == BuildSubmission.edit_vote_id)
                | (BuildSubmission.edit_vote_id.is_(None) & BuildVoteSession.proposal_revision.is_(None)),
            )
            .exists()
        )
        replied = replied_submission() if replies else false()
        pending = BuildSubmission.decision == SubmissionStatus.PENDING
        reason = case(
            (replied, ReviewReason.REPLY.value),
            (~pending, None),
            (voting, ReviewReason.VOTE.value),
            (BuildSubmission.edit_vote_id.is_not(None), ReviewReason.UNAPPLIED.value),
            else_=ReviewReason.DECISION.value,
        )
        match view:
            case ReviewView.OPEN:
                where = pending | replied
            case ReviewView.AUTHOR:
                where = (BuildSubmission.decision == SubmissionStatus.CHANGES_REQUESTED) & ~replied
            case ReviewView.DECIDED:
                where = BuildSubmission.decision.in_(COMPLETED_SUBMISSIONS.statuses)
        query = (
            select(BuildSubmission, Build.display_name, Build.submission_status, reason)
            .outerjoin(Build, Build.id == BuildSubmission.build_id)
            .where(where)
        )
        page = await KeysetOrder(
            f"{view}_reviews",
            BuildSubmission.submitted_at,
            BuildSubmission.id,
            descending=view is not ReviewView.OPEN,
        ).page(self._active_session(), query, selector, page_size=page_size)
        return page.with_items(
            ReviewedSubmission(self._submission_summary(*row), None if waits is None else ReviewReason(waits))
            for *row, waits in page.items
        )

    async def submission(
        self, identifier: UUID, owner: int | None, review_session_id: int | None = None
    ) -> SubmissionDetail | None:
        session = self._active_session()
        query = (
            select(BuildSubmission, Build.display_name, Build.submission_status, Build.revision, SOURCE_DELETED)
            .outerjoin(Build, Build.id == BuildSubmission.build_id)
            .where(BuildSubmission.id == identifier)
        )
        found = (await session.execute(query)).one_or_none()
        if found is None:
            return None
        row, title, status, revision, source_deleted = found
        votes = select(BuildVoteSession).where(BuildVoteSession.build_id == row.build_id)
        if row.edit_vote_id is not None:
            votes = votes.where(BuildVoteSession.vote_session_id == row.edit_vote_id)
        else:
            votes = votes.where(BuildVoteSession.proposal_revision.is_(None))
        if review_session_id is not None:
            votes = votes.where(BuildVoteSession.vote_session_id == review_session_id)
        vote = await session.scalar(votes.order_by(BuildVoteSession.vote_session_id.desc()).limit(1))
        if review_session_id is not None and vote is None:
            return None
        vote_id = vote.vote_session_id if vote is not None else None
        as_voter = owner is not None and row.submitter_account_id != owner
        if as_voter:
            review = await session.get(VoteSession, vote_id) if vote_id is not None else None
            if review is None or review.status is not VoteStatus.OPEN:
                return None
        submitted = cast(dict[str, JsonValue], row.visible_content)
        review_revision = row.base_revision or revision
        if row.base_revision is None and row.decision not in ACTIVE_SUBMISSIONS.statuses:
            review_revision = row.decided_revision - 1 if row.decided_revision else None
        if review_session_id is not None and vote is not None:
            review_revision = vote.proposal_revision or vote.reviewed_revision
        reviewed = (
            await session.scalar(
                select(BuildHistorySnapshot.snapshot)
                .where(
                    BuildHistorySnapshot.build_id == row.build_id,
                    BuildHistorySnapshot.build_revision == review_revision,
                )
                .order_by(BuildHistorySnapshot.id.desc())
                .limit(1)
            )
            if review_revision is not None
            else None
        )
        reviewed_facts, changes = reviewed_submission(submitted, reviewed or {})
        if row.edit_vote_id is not None:
            changes = tuple(SubmissionChange(*change) for change in vote.changes) if vote is not None else ()
        return SubmissionDetail(
            self._submission_summary(row, title, status),
            row.base_revision,
            vote_id,
            submitted,
            review_revision,
            reviewed_facts,
            comment=vote.comment if vote is not None else None,
            changes=changes,
            as_voter=as_voter,
            source_deleted=source_deleted,
        )

    async def is_voted_on(self, build_id: int) -> bool:
        """Whether a new build's review vote is open."""
        return bool(
            await self._active_session().scalar(
                select(
                    select(BuildVoteSession.vote_session_id)
                    .join(VoteSession, VoteSession.id == BuildVoteSession.vote_session_id)
                    .where(
                        BuildVoteSession.build_id == build_id,
                        BuildVoteSession.proposal_revision.is_(None),
                        VoteSession.status == VoteStatus.OPEN,
                    )
                    .exists()
                )
            )
        )

    async def session(self, account_id: int, *, staff: bool) -> tuple[SessionUser, SessionCounts]:
        unread = (
            select(func.count())
            .select_from(InboxNotification)
            .where(
                *inbox_predicates(account_id, InboxVisibility(include_staff=staff)), InboxNotification.read_at.is_(None)
            )
        )
        drafts = select(
            func.count(SubmissionDraft.id).label("active"),
            func.count(SubmissionDraft.id)
            .filter(SubmissionDraft.status == DraftStatus.NEEDS_ATTENTION)
            .label("attention"),
        ).where(
            SubmissionDraft.owner_account_id == account_id,
            SubmissionDraft.unexpired(Instant.now()),
            SubmissionDraft.status.in_((DraftStatus.EDITING, DraftStatus.PROCESSING, DraftStatus.NEEDS_ATTENTION)),
        )
        draft_counts = drafts.subquery()
        discord_identity = (
            select(func.min(AccountIdentity.id))
            .where(
                AccountIdentity.account_id == account_id,
                AccountIdentity.provider == IdentityProvider.DISCORD,
                AccountIdentity.avatar_key.is_not(None),
            )
            .scalar_subquery()
        )
        query = (
            select(
                Account.public_account_id,
                Account.time_zone,
                AccountIdentity,
                unread.scalar_subquery(),
                draft_counts.c.active,
                draft_counts.c.attention,
            )
            .select_from(Account)
            .join(draft_counts, true())
            .outerjoin(Creator, Creator.account_id == Account.id)
            .outerjoin(
                AccountIdentity,
                (AccountIdentity.id == func.coalesce(Creator.avatar_identity_id, discord_identity))
                & (AccountIdentity.account_id == Account.id),
            )
            .where(Account.id == account_id)
        )
        session = self._active_session()
        row = (await session.execute(query)).one_or_none()
        if row is None:
            raise AccountNotFoundError(account_id)
        public_id, time_zone, avatar, unread_count, active, attention = row
        names = await account_names(session, (account_id,), private=True)
        user = SessionUser(public_id, names.get(account_id), avatar_url_for(avatar) if avatar else None, time_zone)
        return user, SessionCounts(unread_count, active, attention, None)

    async def build_state(self, account_id: int, build: Build) -> tuple[dict[UUID, int], ViewerBallot | None]:
        ids, credits = creator_public_ids(), attributed_credits()
        follows = (
            select(Creator.public_id, NotificationSubscription.id)
            .join(ids, ids.c.public_id == NotificationSubscription.creator_id)
            .join(Creator, Creator.id == ids.c.creator_id)
            .where(
                NotificationSubscription.account_id == account_id,
                NotificationSubscription.enabled,
                Creator.id.in_(select(credits.c.creator_id).where(credits.c.build_id == build.id)),
            )
        )
        active = (
            select(BuildVoteSession.vote_session_id)
            .join(VoteSession, VoteSession.id == BuildVoteSession.vote_session_id)
            .where(BuildVoteSession.build_id == build.id, VoteSession.status == VoteStatus.OPEN)
            .order_by(BuildVoteSession.vote_session_id.desc())
            .limit(1)
        )
        ballot = select(Vote.vote_session_id, Vote.option_identifier).where(
            Vote.account_id == account_id, Vote.vote_session_id == active.scalar_subquery()
        )
        session = self._active_session()
        subscriptions = {key: value for key, value in await session.execute(follows)}
        row = (await session.execute(ballot)).one_or_none()
        return subscriptions, ViewerBallot(*row) if row else None

    async def subscription(self, account_id: int, target: SubscriptionTarget) -> int | None:
        query = select(NotificationSubscription.id).where(
            NotificationSubscription.enabled,
            NotificationSubscription.account_id == account_id,
            NotificationSubscription.kind == target.kind,
            NotificationSubscription.creator_id.is_not_distinct_from(target.creator_id),
            NotificationSubscription.record_id.is_not_distinct_from(target.record_id),
            NotificationSubscription.record_scope.is_not_distinct_from(target.record_scope),
            NotificationSubscription.record_filter.is_not_distinct_from(target.record_filter),
        )
        session = self._active_session()
        return await session.scalar(query)

    async def creator(self, account_id: int, public_id: UUID) -> CreatorViewer:
        # Someone may follow the page by the address it had before a merge.
        ids = creator_public_ids()
        person = select(ids.c.creator_id).where(ids.c.public_id == public_id).scalar_subquery()
        sub = (
            select(NotificationSubscription.id)
            .join(ids, ids.c.public_id == NotificationSubscription.creator_id)
            .where(
                NotificationSubscription.account_id == account_id,
                NotificationSubscription.enabled,
                ids.c.creator_id == person,
            )
            .limit(1)
            .scalar_subquery()
        )
        session = self._active_session()
        is_self, subscription = (
            await session.execute(select(Account.public_account_id == public_id, sub).where(Account.id == account_id))
        ).one()
        return CreatorViewer(subscription, is_self)
