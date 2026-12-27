"""Account isolation and queue visibility in the browser read model."""

from dataclasses import replace
from functools import partial

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.domain import IdentityProvider
from squid.core.accounts.infrastructure.repository import PostgresAccountRepository
from squid.core.accounts.models import Account
from squid.core.actors import ActingContext, UserActor
from squid.core.auth.application.viewer import SessionCounts, ViewerQueries
from squid.core.builds.form import SubmissionOrigin
from squid.core.errors import NotFoundError
from squid.core.notifications.domain import SubscriptionKind, SubscriptionTarget
from squid.core.notifications.models import NotificationSubscription
from squid.core.permissions.application.services import PermissionService
from squid.core.permissions.domain.catalogue import ACCOUNT_SELF_READ, BUILD_SUBMISSION_VIEW_PENDING
from squid.core.permissions.errors import PermissionDeniedError
from squid.core.submissions.domain.drafts import DraftStatus
from squid.core.submissions.models.entities import SubmissionDraft
from squid.core.submissions.models.reviews import BuildSubmission
from tests.support.database import TEST_WORKER


async def test_browser_reads_and_links_are_scoped_to_the_account(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with migrated_session_factory.begin() as session:
        owner, other = Account(), Account()
        session.add_all([owner, other])
        await session.flush()
        for account, status in [(owner, DraftStatus.NEEDS_ATTENTION), (other, DraftStatus.EDITING)]:
            session.add(
                SubmissionDraft(
                    owner_account_id=account.id,
                    schema_id="door",
                    schema_revision=1,
                    category="door",
                    status=status,
                    origin=SubmissionOrigin.WEB,
                    expires_at=Instant.now().add(hours=1),
                )
            )
        submission = BuildSubmission(
            build_id=123,
            submitter_account_id=owner.id,
            finalization_job_id=owner.public_account_id,
            content={"spec": {"description": "Original description"}, "owner_account_id": owner.id},
        )
        session.add(submission)
        subscription = NotificationSubscription(
            account_id=owner.id, kind=SubscriptionKind.CREATOR, creator_id=other.public_account_id
        )
        session.add(subscription)
        accounts = PostgresAccountRepository(lambda: session, "test-pepper")
        assert await accounts.link_browser_identity(owner.id, IdentityProvider.DISCORD, "123")
        assert await accounts.link_browser_identity(owner.id, IdentityProvider.DISCORD, "123")
        assert not await accounts.link_browser_identity(other.id, IdentityProvider.DISCORD, "123")
        await accounts.record_avatar_key(IdentityProvider.DISCORD, "123", "a1b2")
    views = partial(
        ViewerQueries,
        partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER),
        PermissionService(uow_factory=partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)),
    )
    owner_context = ActingContext.direct(UserActor(account_id=owner.id))
    staff = UserActor(account_id=other.id, is_bot_owner=True)
    staff_context = ActingContext.direct(staff)
    user, counts, allowed = await views(actor=owner_context.effective).session()
    assert BUILD_SUBMISSION_VIEW_PENDING.name not in allowed
    assert user.id == owner.public_account_id
    assert user.avatar_url is not None
    assert "/123/a1b2" in user.avatar_url
    assert counts == SessionCounts(0, 1, 1, None)
    _, counts, allowed = await views(actor=staff_context.effective).session()
    assert BUILD_SUBMISSION_VIEW_PENDING.name in allowed
    assert counts == SessionCounts(0, 1, 0, None)
    assert (
        await views(actor=owner_context.effective).creator(other.public_account_id)
    ).subscription_id == subscription.id
    assert (await views(actor=staff_context.effective).creator(other.public_account_id)).is_self
    assert (
        await views(actor=staff_context.effective).subscription(
            SubscriptionTarget(SubscriptionKind.CREATOR, creator_id=other.public_account_id)
        )
        is None
    )

    limited = ActingContext.direct(replace(staff, credential_scopes=frozenset({ACCOUNT_SELF_READ.name})))
    _, counts, allowed = await views(actor=limited.effective).session()
    assert counts.review_queue is None
    assert allowed == (ACCOUNT_SELF_READ.name,)
    own_detail = await views(actor=owner_context.effective).submission(submission.id)
    assert own_detail.facts == {"description": "Original description"}
    assert not own_detail.can_approve
    assert (await views(actor=staff_context.effective).submission(submission.id)).submission == own_detail.submission
    with pytest.raises(NotFoundError):
        await views(actor=limited.effective).submission(submission.id)
    denied = ActingContext.direct(replace(staff, credential_scopes=frozenset()))
    with pytest.raises(PermissionDeniedError):
        await views(actor=denied.effective).creator(other.public_account_id)
