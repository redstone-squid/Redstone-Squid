"""Review decisions fence stale screens and authorize undo independently."""

from unittest.mock import AsyncMock

import pytest

from squid.core.actors import ActingContext, UserActor
from squid.core.builds.application.edits import BUILD_STATUS_EDIT, BuildReviewUnitOfWork, BuildStatusEdit
from squid.core.builds.domain import BuildStatus
from squid.core.builds.errors import BuildNotPublishedError
from squid.core.builds.models import Door
from squid.core.edits.domain import EditCommand, EditTarget, EditValues, Revision, RevisionConflictError
from squid.core.errors import AuthorizationError
from squid.core.permissions.application.services import PermissionService
from squid.core.permissions.domain.catalogue import BUILD_SUBMISSION_APPROVE, BUILD_SUBMISSION_REJECT
from squid.core.submissions.errors import SubmissionNotPendingError


@pytest.mark.parametrize("status", [BuildStatus.APPROVED, BuildStatus.REJECTED])
async def test_review_captures_status_and_checks_current_permission(status: BuildStatus) -> None:
    uow = AsyncMock(spec=BuildReviewUnitOfWork)
    uow.builds = AsyncMock()
    uow.builds.get_for_update.return_value = Door(id=7, revision=3, submission_status=BuildStatus.PENDING)
    permissions = AsyncMock(spec=PermissionService)
    permissions.require.return_value = None
    actor = UserActor(account_id=1)
    uow.context = ActingContext.direct(actor)
    command = EditCommand(
        BUILD_STATUS_EDIT, (Revision(EditTarget.build(7), 3),), EditValues.of({"submission_status": status})
    )
    handler = BuildStatusEdit(permissions)
    prepared = await handler.prepare(uow, command)
    assert prepared.before.unpack() == {"submission_status": BuildStatus.PENDING}
    assert prepared.after.unpack() == {"submission_status": status}
    permission = BUILD_SUBMISSION_APPROVE if status is BuildStatus.APPROVED else BUILD_SUBMISSION_REJECT
    permissions.require.assert_awaited_once_with(actor, permission, uow=uow)
    permissions.require.side_effect = AuthorizationError
    with pytest.raises(AuthorizationError):
        await handler.prepare(uow, command)


async def test_only_a_take_down_rejects_a_published_build() -> None:
    uow = AsyncMock(spec=BuildReviewUnitOfWork)
    uow.builds = AsyncMock()
    handler = BuildStatusEdit(AsyncMock(spec=PermissionService))
    uow.context = ActingContext.direct(UserActor(account_id=1))

    async def reject(previous: BuildStatus, *, take_down: bool) -> None:
        uow.builds.get_for_update.return_value = Door(id=7, revision=4, submission_status=previous)
        values = EditValues.of({"submission_status": BuildStatus.REJECTED, "take_down": take_down})
        await handler.prepare(uow, EditCommand(BUILD_STATUS_EDIT, (Revision(EditTarget.build(7), 4),), values))

    await reject(BuildStatus.APPROVED, take_down=True)
    with pytest.raises(SubmissionNotPendingError):
        await reject(BuildStatus.APPROVED, take_down=False)
    for unpublished in (BuildStatus.PENDING, BuildStatus.REJECTED):
        with pytest.raises(BuildNotPublishedError):
            await reject(unpublished, take_down=True)


async def test_review_rejects_stale_revision_and_already_decided_build() -> None:
    uow = AsyncMock(spec=BuildReviewUnitOfWork)
    uow.builds = AsyncMock()
    uow.builds.get_for_update.return_value = Door(id=7, revision=4, submission_status=BuildStatus.REJECTED)
    handler = BuildStatusEdit(AsyncMock(spec=PermissionService))
    uow.context = ActingContext.direct(UserActor(account_id=1))
    values = EditValues.of({"submission_status": BuildStatus.APPROVED})
    with pytest.raises(RevisionConflictError):
        await handler.prepare(uow, EditCommand(BUILD_STATUS_EDIT, (Revision(EditTarget.build(7), 3),), values))
    with pytest.raises(SubmissionNotPendingError):
        await handler.prepare(uow, EditCommand(BUILD_STATUS_EDIT, (Revision(EditTarget.build(7), 4),), values))


async def test_undo_requires_the_original_decision_permission() -> None:
    uow = AsyncMock(spec=BuildReviewUnitOfWork)
    uow.builds = AsyncMock()
    uow.builds.get_for_update.return_value = Door(id=7, revision=4, submission_status=BuildStatus.REJECTED)
    permissions = AsyncMock(spec=PermissionService)
    permissions.require.side_effect = AuthorizationError
    actor = UserActor(account_id=1)
    uow.context = ActingContext.direct(actor)
    command = EditCommand(
        BUILD_STATUS_EDIT,
        (Revision(EditTarget.build(7), 4),),
        EditValues.of({"submission_status": BuildStatus.PENDING}),
        purpose="undo",
    )
    with pytest.raises(AuthorizationError):
        await BuildStatusEdit(permissions).prepare(uow, command)
    permissions.require.assert_awaited_once_with(actor, BUILD_SUBMISSION_REJECT, uow=uow)
