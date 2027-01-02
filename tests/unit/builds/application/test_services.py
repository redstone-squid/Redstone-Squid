"""Build application service tests."""

from collections.abc import AsyncGenerator, Iterable, Sequence
from contextlib import asynccontextmanager
from copy import copy
from dataclasses import replace
from functools import partial
from typing import cast, override
from unittest.mock import AsyncMock
from uuid import UUID

import pytest

from squid.core.actors import ActingContext, Actor, AnonymousActor, UserActor, WorkerActor
from squid.core.builds.application import RestrictionDefinition
from squid.core.builds.application.ports import CreditDetailRepository
from squid.core.builds.application.queries import BuildAccess
from squid.core.builds.application.services import (
    BuildService,
)
from squid.core.builds.application.tags import TagResolution
from squid.core.builds.domain import BuildStatus, normalize_tag_name
from squid.core.builds.domain.credits import Credit
from squid.core.builds.errors import (
    BuildBusyError,
    BuildNotFoundError,
)
from squid.core.builds.models import Build, Door, OtherBuild
from squid.core.conversations.application import ConversationRepository
from squid.core.conversations.domain import NewEntry, Subject
from squid.core.errors import AuthorizationError
from squid.core.messages.domain import MessageRef
from squid.core.permissions.application import PermissionService
from squid.core.permissions.application.ports import PermissionRepository, PermissionSubject, SubjectRecords
from squid.core.permissions.models import PermissionGrant
from squid.core.submissions.domain.build_edit import DraftFileEdit
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.models import TagAssignment, TagDefinition
from tests.support.permissions import permission_uow_factory
from tests.support.unit_of_work import FakeBuildEditing, PublishingFakeUnitOfWork


class FakeBuildRepository(FakeBuildEditing):
    def __init__(self, build: Build | None = None) -> None:
        self.build = build
        self.saved: list[Build] = []
        self.confirmed: list[Build] = []
        self.denied: list[Build] = []
        self.events: list[str] = []

    async def save(self, build: Build) -> None:
        self.events.append("save")
        self.saved.append(build)

    async def nominated_creators(self, credits: Iterable[Credit]) -> dict[UUID, int]:
        return {}

    async def apply_files(self, build: Build, files: DraftFileEdit, author_account_id: int) -> None:
        raise NotImplementedError

    async def has_schematic(self, build_id: int, *, without: Sequence[int] = ()) -> bool:
        raise NotImplementedError

    async def change_category(self, current: Build, target: Build) -> int:
        raise NotImplementedError

    async def set_status(self, build: Build, status: BuildStatus) -> None:
        build.submission_status = status

    async def approve(self, build: Build) -> None:
        self.confirmed.append(build)

    async def reject(self, build: Build) -> None:
        self.denied.append(build)

    async def get_for_update(self, build_id: int) -> Build | None:
        return await self.get(build_id)

    async def get(self, build_id: int) -> Build | None:
        if self.build is not None and self.build.id == build_id:
            return self.build
        return None

    async def get_many(self, build_ids: Sequence[int]) -> Sequence[Build]:
        return [self.build] if self.build is not None and self.build.id in build_ids else []

    async def get_by_source_submission_draft_id(self, draft_id: UUID) -> Build | None:
        if self.build is not None and self.build.source_submission_draft_id == draft_id:
            return self.build
        return None

    async def next_attachment_review(self, after: int) -> int | None:
        if self.build and self.build.id and self.build.id > after and self.build.extra_info.get("attachment_failures"):
            return self.build.id
        return None

    async def list_for_source_message(self, message_id: int) -> Sequence[BuildAccess]:
        build = self.build
        # ORM identity columns may still be None before flush.
        if build is None or build.id is None:  # pyright: ignore[reportUnnecessaryComparison]
            return []
        assert build.submission_status is not None
        assert build.submitter_account_id is not None
        return [
            BuildAccess(build.id, build.submission_status, build.submitter_account_id)
            for source in build.source_messages
            if source.id == message_id
        ]


class FakeRestrictionRepository:
    async def fetch_all_restrictions(self) -> list[RestrictionDefinition]:
        return [RestrictionDefinition("Seamless", "wiring-placement")]

    async def add_alias(self, restriction: str, alias: str) -> None:
        return None

    async def replace_alias(self, restriction: str, alias: str, expected: bool, replacement: bool) -> bool:
        raise NotImplementedError


class EmptyPermissions:
    async def load_for_subject(self, subject: PermissionSubject) -> SubjectRecords:
        return SubjectRecords(epoch=1, subject=subject)

    async def epoch(self) -> int:
        return 1


def copy_repository(repository: FakeBuildRepository) -> FakeBuildRepository:
    clone = copy(repository)
    clone.build = None if repository.build is None else repository.build.copy_for_edit()
    clone.saved = list(repository.saved)
    clone.confirmed = list(repository.confirmed)
    clone.denied = list(repository.denied)
    return clone


class EntryLog:
    """Conversation entries a decision appends; the service under test only appends."""

    def __init__(self) -> None:
        self.entries: list[NewEntry] = []

    async def append(self, _subject: Subject, entry: NewEntry, **_: object) -> int:
        self.entries.append(entry)
        return len(self.entries)

    async def record_edit(self, _build: Build, _account_id: int) -> None: ...


class BuildScope(PublishingFakeUnitOfWork[FakeBuildRepository]):
    def __init__(self, repository: FakeBuildRepository, permissions: PermissionRepository | None = None) -> None:
        super().__init__(repository, clone=copy_repository)
        self.permissions = permissions or EmptyPermissions()
        self.conversations = cast(ConversationRepository, EntryLog())
        self.creators = AsyncMock(spec=CreditDetailRepository)

    @override
    async def commit(self) -> None:
        await super().commit()
        self.state.events.append("commit")

    @property
    @override
    def builds(self) -> FakeBuildRepository:
        return self.state


class FakeBuildLocks:
    def __init__(self) -> None:
        self.acquire_result = True
        self.acquisitions: list[tuple[int, bool, float]] = []
        self.releases: list[int] = []
        self.cleanups = 0

    async def acquire(self, build_id: int, *, blocking: bool = True, timeout: float = -1) -> bool:
        self.acquisitions.append((build_id, blocking, timeout))
        return self.acquire_result

    async def release(self, build_id: int) -> None:
        self.releases.append(build_id)

    async def clean_stale(self) -> None:
        self.cleanups += 1

    @asynccontextmanager
    async def locked(self, build_id: int, *, timeout: float = 30) -> AsyncGenerator[None]:
        if not await self.acquire(build_id, blocking=True, timeout=timeout):
            raise BuildBusyError(build_id)
        try:
            yield
        finally:
            await self.release(build_id)


class FakeTagResolver:
    """Resolve configured restriction and pattern names to official tag assignments.

    known_restrictions maps names to restriction types; known_patterns supplies pattern names.
    Matching normalizes case and whitespace. Unknown names are returned in normalized form.
    The fake ignores build_kind and does not look up aliases.
    """

    def __init__(
        self,
        known_restrictions: dict[str, str] | None = None,
        known_patterns: tuple[str, ...] = ("Regular", "Full Lamp"),
    ) -> None:
        self.known_restrictions = known_restrictions or {
            "Seamless": "wiring-placement",
            "Not Locational": "miscellaneous",
            "Locational with fixes": "miscellaneous",
            "Directional": "miscellaneous",
            "Directional with fixes": "miscellaneous",
        }
        self.known_patterns = known_patterns

    async def resolve_tags(
        self, *, build_kind: str | None, restrictions: Sequence[str], patterns: Sequence[str]
    ) -> TagResolution:
        del build_kind
        restriction_lookup = {
            normalize_tag_name(name): (name, bucket) for name, bucket in self.known_restrictions.items()
        }
        pattern_lookup = {normalize_tag_name(name): name for name in self.known_patterns}
        assignments: list[TagAssignment] = []
        unknown_restrictions: set[str] = set()
        unknown_patterns: set[str] = set()
        next_id = 1
        for requested in dict.fromkeys(restrictions):
            match = restriction_lookup.get(normalize_tag_name(requested))
            if match is None:
                unknown_restrictions.add(normalize_tag_name(requested))
                continue
            name, bucket = match
            assignments.append(
                TagAssignment(
                    definition=TagDefinition(
                        id=next_id,
                        stable_key=normalize_tag_name(name).replace(" ", "-"),
                        display_name=name,
                        authority=TagAuthority.OFFICIAL,
                        semantic_kind=TagSemanticKind.RESTRICTION,
                        value_type=TagValueType.NONE,
                        moderation_status=TagModerationStatus.APPROVED,
                        restriction_type=bucket,
                    )
                )
            )
            next_id += 1
        for requested in dict.fromkeys(patterns):
            name = pattern_lookup.get(normalize_tag_name(requested))
            if name is None:
                unknown_patterns.add(normalize_tag_name(requested))
                continue
            assignments.append(
                TagAssignment(
                    definition=TagDefinition(
                        id=1000 + next_id,
                        stable_key="pattern-" + normalize_tag_name(name).replace(" ", "-"),
                        display_name=name,
                        authority=TagAuthority.OFFICIAL,
                        semantic_kind=TagSemanticKind.PATTERN,
                        value_type=TagValueType.NONE,
                        moderation_status=TagModerationStatus.APPROVED,
                    )
                )
            )
            next_id += 1
        return TagResolution(
            assignments=tuple(assignments),
            unknown_restrictions=frozenset(unknown_restrictions),
            unknown_patterns=frozenset(unknown_patterns),
        )

    async def showcase_definitions(self, keys: Sequence[str]) -> Sequence[TagDefinition]:
        return [definition for definition in SHOWCASE_TAGS.values() if definition.stable_key in keys]


def _showcase(tag_id: int, key: str, value_type: TagValueType = TagValueType.NONE) -> TagDefinition:
    return TagDefinition(
        id=tag_id,
        stable_key=key,
        display_name=key.title(),
        authority=TagAuthority.USER,
        semantic_kind=TagSemanticKind.SHOWCASE,
        value_type=value_type,
        moderation_status=TagModerationStatus.APPROVED,
    )


SHOWCASE_TAGS = {
    "compact": _showcase(2001, "compact"),
    "tileable": _showcase(2002, "tileable"),
    "speed": _showcase(2003, "speed", TagValueType.NUMERIC),
    "label": _showcase(2004, "label", TagValueType.TEXT),
}


def build_service(
    repository: FakeBuildRepository,
    locks: FakeBuildLocks | None = None,
    *,
    permissions: PermissionRepository | None = None,
) -> partial[BuildService]:
    return partial(
        BuildService,
        locks or FakeBuildLocks(),
        FakeRestrictionRepository(),
        FakeTagResolver(),
        permissions=None if permissions is None else PermissionService(uow_factory=permission_uow_factory(permissions)),
        uow_factory=lambda: BuildScope(repository, permissions),
    )


@pytest.fixture
def existing_build() -> Door:
    return Door(
        id=42,
        submitter_account_id=1,
        submission_status=BuildStatus.PENDING,
        miscellaneous_restrictions=["Not Locational", "Directional with fixes", "Other"],
        description="old",
        server_address="old.example",
        server_coordinates="1 2 3",
    )


async def test_status_changes_and_cleanup_use_lock_manager(existing_build: Door) -> None:
    repository = FakeBuildRepository(existing_build)
    locks = FakeBuildLocks()
    service = build_service(repository, locks)

    await service(actor=WorkerActor(worker_name="events.core.vote_session.closed")).approve(
        42, operation="edit", source="test"
    )
    await service(actor=WorkerActor(worker_name="events.core.vote_session.closed")).reject(
        42, operation="edit", source="test"
    )
    await service(actor=WorkerActor(worker_name="test-worker")).clean_stale_locks()

    assert [build.id for build in repository.confirmed] == [existing_build.id]
    assert [build.id for build in repository.denied] == [existing_build.id]
    assert len(locks.acquisitions) == 2
    assert locks.releases == [42, 42]
    assert locks.cleanups == 1


async def test_save_commits_without_waiting_for_an_embedding() -> None:
    repository = FakeBuildRepository()
    locks = FakeBuildLocks()
    service = BuildService(
        locks,
        FakeRestrictionRepository(),
        FakeTagResolver(),
        uow_factory=lambda: BuildScope(repository),
        actor=WorkerActor(worker_name="test"),
    )
    build = Door(id=42)
    repository.build = build.copy_for_edit()

    await service.save(build, operation="edit", source="test")

    assert build.versions == []
    assert build.embedding is None
    assert repository.saved == [build]
    assert locks.acquisitions == [(42, True, 30)]
    assert locks.releases == [42]
    assert repository.events == ["save", "commit"]


class TestAuthorizedEditing:
    """Pending submission owners can edit; other edits require the shared permission."""

    OWNER = UserActor(account_id=1)
    STRANGER = UserActor(account_id=2)

    @staticmethod
    def _permissions(*held: str) -> PermissionRepository:
        class Store:
            async def load_for_subject(self, subject: PermissionSubject) -> SubjectRecords:
                return SubjectRecords(
                    epoch=1,
                    grants=tuple(PermissionGrant(pattern=node, effect=1, subject_account_id=2) for node in held),
                    subject=subject,
                )

            async def epoch(self) -> int:
                return 1

        return Store()

    @pytest.mark.parametrize(
        ("actor", "granted", "visible"),
        [
            (AnonymousActor(), "", False),
            (UserActor(account_id=1), "", True),
            (UserActor(account_id=2), "", False),
            (UserActor(account_id=2), "build.submission.edit", True),
            (UserActor(account_id=2), "build.submission.view_pending", True),
            (UserActor(account_id=2, credential_scopes=frozenset()), "build.submission.edit", False),
            (UserActor(account_id=1, credential_scopes=frozenset({"account.self.read"})), "", False),
            (WorkerActor(worker_name="submission-finalization"), "", True),
        ],
    )
    async def test_private_build_lookups_share_visibility(self, actor: Actor, granted: str, visible: bool) -> None:
        draft_id = UUID(int=12)
        build = OtherBuild(
            id=42,
            submission_status=BuildStatus.PENDING,
            submitter_account_id=1,
            source_submission_draft_id=draft_id,
            source_messages=(MessageRef(id=9),),
        )
        service = build_service(
            FakeBuildRepository(build), permissions=self._permissions(*([granted] if granted else []))
        )
        context = ActingContext.direct(actor)
        assert (await service(actor=context.effective).get(42) is not None) is visible
        assert (
            await service(actor=context.effective).get_by_source_submission_draft_id(draft_id) is not None
        ) is visible
        assert list(await service(actor=context.effective).list_ids_for_source_message(9)) == ([42] if visible else [])

    @pytest.mark.parametrize("outcome", ["approve", "reject"])
    async def test_moderation_requires_its_grant_or_closed_vote_delivery(
        self, existing_build: Door, outcome: str
    ) -> None:
        repository = FakeBuildRepository(existing_build)
        service = build_service(repository, permissions=self._permissions())
        for actor in (self.STRANGER, WorkerActor(worker_name="unrelated")):
            with pytest.raises(AuthorizationError):
                await getattr(service(actor=actor), outcome)(42, source="vote_outcome")
        assert repository.confirmed == []
        assert repository.denied == []
        granted = build_service(repository, permissions=self._permissions(f"build.submission.{outcome}"))
        await getattr(granted(actor=self.STRANGER), outcome)(42, source="moderator")
        assert repository.confirmed or repository.denied

    async def test_the_owner_may_edit_their_pending_build(self, existing_build: Door) -> None:
        repository = FakeBuildRepository(existing_build)
        service = build_service(repository, permissions=self._permissions())

        build = await service(actor=self.OWNER).apply_edit(42, replace(existing_build.spec(), description="mine"))

        assert build.description == "mine"
        assert len(repository.saved) == 1

    async def test_a_non_owner_without_the_node_is_refused_without_committing(self, existing_build: Door) -> None:
        repository = FakeBuildRepository(existing_build)
        service = build_service(repository, permissions=self._permissions())

        with pytest.raises(BuildNotFoundError):
            await service(actor=self.STRANGER).apply_edit(42, replace(existing_build.spec(), description="theirs"))

        assert repository.saved == []


async def test_permission_revoked_during_preparation_prevents_commit(
    existing_build: Door, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Permissions(EmptyPermissions):
        held = True

        @override
        async def load_for_subject(self, subject: PermissionSubject) -> SubjectRecords:
            return SubjectRecords(
                epoch=1,
                grants=(PermissionGrant(pattern="build.submission.edit", effect=1, subject_account_id=2),)
                if self.held
                else (),
                subject=subject,
            )

    permissions = Permissions()
    repository = FakeBuildRepository(existing_build)
    service = build_service(repository, permissions=permissions)(actor=UserActor(account_id=2))

    prepare = service._prepare_for_persistence

    async def prepare_and_change(build: Build) -> None:
        await prepare(build)
        permissions.held = False

    monkeypatch.setattr(service, "_prepare_for_persistence", prepare_and_change)
    with pytest.raises(AuthorizationError):
        await service.apply_edit(42, replace(existing_build.spec(), description="denied"))
    assert repository.saved == []


@pytest.mark.parametrize("status", [BuildStatus.APPROVED, BuildStatus.REJECTED])
async def test_vote_outcome_leaves_an_existing_decision_unchanged(existing_build: Door, status: BuildStatus) -> None:
    existing_build.submission_status = status
    repository = FakeBuildRepository(existing_build)
    service = build_service(repository)
    await service(actor=WorkerActor(worker_name="events.core.vote_session.closed")).approve(42, source="vote_outcome")
    await service(actor=WorkerActor(worker_name="events.core.vote_session.closed")).reject(42, source="vote_outcome")
    assert repository.confirmed == []
    assert repository.denied == []
    assert existing_build.submission_status is status
