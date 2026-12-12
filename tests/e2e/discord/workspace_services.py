"""Application data consumed by the simulated Discord workspaces."""

from collections.abc import Sequence
from typing import override
from uuid import UUID

from whenever import Instant

from squid.core.actors import UserActor
from squid.core.notifications import (
    NotificationPreferences,
    NotificationService,
    PendingNotificationDelivery,
)
from squid.core.notifications.application import Inbox, InboxEntry, NotificationEditorSnapshot
from squid.core.notifications.domain import (
    ALL_INBOX_ITEMS,
    InboxListFilters,
    NotificationKind,
    NotificationMessage,
    NotifiedBuild,
)
from squid.core.pagination import FIRST_PAGE, Page, PageSelector
from squid.core.permissions.application import PermissionService
from squid.core.permissions.application.ports import PermissionSubject, SubjectRecords
from squid.core.permissions.domain import Effect, PermissionNode
from squid.core.permissions.models import PermissionGrant
from squid.core.submissions.application.inference_runs import SubmissionInferenceRuns
from tests.support.acting import ActorBound
from tests.support.permissions import permission_uow_factory


class WorkspaceRules:
    def __init__(self, nodes: tuple[PermissionNode, ...]) -> None:
        self.nodes = nodes

    async def load_for_subject(self, subject: PermissionSubject) -> SubjectRecords:
        grants = tuple(
            PermissionGrant(pattern=node.name, effect=Effect.ALLOW, subject_account_id=subject.account_id)
            for node in self.nodes
            if isinstance(subject, UserActor) and subject.discord_guild_admin and subject.account_id is not None
        )
        return SubjectRecords(1, subject, grants=grants)

    async def epoch(self) -> int:
        return 1


def staff_permissions(*nodes: PermissionNode) -> PermissionService:
    return PermissionService(uow_factory=permission_uow_factory(WorkspaceRules(nodes)))


class WorkspaceInbox(ActorBound, NotificationService):
    def __init__(self, account_id: int) -> None:
        self.account_id = account_id

    @override
    async def editor_snapshot(self) -> NotificationEditorSnapshot:
        actor = self.acting_actor()
        account_id = actor.require_account_id()
        assert account_id == self.account_id
        return NotificationEditorSnapshot(NotificationPreferences(account_id), ())

    @override
    async def inbox(
        self, *, selector: PageSelector = FIRST_PAGE, page_size: int = 20, filters: InboxListFilters = ALL_INBOX_ITEMS
    ) -> Inbox:
        actor = self.acting_actor()
        account_id = actor.require_account_id()
        assert account_id == self.account_id
        inbox_item = InboxEntry(
            3, 1, Instant.now(), None, NotificationMessage(NotificationKind.BUILD_CONFIRMED, NotifiedBuild(9))
        )
        return Inbox(Page(items=(inbox_item,), total=1, next=None, prev=None), unread_count=1)

    @override
    async def claim_deliveries(self, *, limit: int = 20) -> Sequence[PendingNotificationDelivery]:
        return ()


class EmptyInference(SubmissionInferenceRuns):
    def __init__(self) -> None:
        pass

    @override
    async def list_active(
        self, *, inbox: bool = False, selector: PageSelector = FIRST_PAGE, page_size: int = 10
    ) -> Page[UUID]:
        return Page((), 0, None, None)
