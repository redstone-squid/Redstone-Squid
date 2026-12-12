"""Version application service tests."""

import builtins
from functools import partial

import pytest
from whenever import Instant

from squid.core.actors import ActingContext, AnonymousActor, UserActor, WorkerActor
from squid.core.errors import AuthorizationError
from squid.core.versions.application.services import VersionService
from squid.core.versions.domain import Edition, MinecraftVersion, VersionCorrection, VersionEntry
from squid.core.versions.errors import VersionNotFoundError
from tests.support.unit_of_work import CommittedState, FakeUnitOfWork
from tests.unit.api.fakes import EmptyPermissionStore


class FakeVersionRepository:
    def __init__(self) -> None:
        self.versions: list[MinecraftVersion] = []

    async def add(
        self, version: MinecraftVersion, *, released_at: Instant | None = None, breaks_compatibility: bool = False
    ) -> VersionEntry:
        self.versions.append(version)
        return VersionEntry(
            len(self.versions), version, released_at=released_at, breaks_compatibility=breaks_compatibility
        )

    async def get(self, version_id: int) -> VersionEntry | None:
        return VersionEntry(version_id, self.versions[version_id - 1]) if 0 < version_id <= len(self.versions) else None

    async def update(self, entry: VersionEntry) -> VersionEntry | None:
        self.versions[entry.id - 1] = entry.version
        return entry

    async def delete(self, version_id: int) -> bool:
        return False

    async def list(self, edition: Edition | None = None) -> builtins.list[VersionEntry]:
        return sorted(
            (
                VersionEntry(index, version)
                for index, version in enumerate(self.versions, start=1)
                if edition is None or version.edition == edition
            ),
            key=lambda entry: entry.version.sort_key,
        )

    async def data_version_for(self, version_label: str) -> int | None:
        return None

    async def label_for_data_version(self, data_version: int) -> str | None:
        return None


class FakeVersionUnitOfWork(FakeUnitOfWork[FakeVersionRepository]):
    @property
    def permissions(self) -> EmptyPermissionStore:
        return EmptyPermissionStore()

    @property
    def versions(self) -> FakeVersionRepository:
        return self.state


async def test_manual_version_add_checks_authority_and_named_announcement_worker_can_publish() -> None:
    committed = CommittedState(FakeVersionRepository())
    service = partial(VersionService, uow_factory=partial(FakeVersionUnitOfWork, committed))
    for context in (ActingContext.direct(UserActor(account_id=55)), ActingContext.worker("unrelated")):
        with pytest.raises(AuthorizationError):
            await service(actor=context.effective).add("1.21.4")
    entry = await service(actor=WorkerActor(worker_name="discord.version-announcement")).add("1.21.4")
    assert entry.version == MinecraftVersion("Java", 1, 21, 4)


async def test_correction_changes_only_supplied_fields_and_requires_authority() -> None:
    committed = CommittedState(FakeVersionRepository())
    committed.value.versions = [MinecraftVersion("Java", 1, 21, 40)]
    service = partial(VersionService, uow_factory=partial(FakeVersionUnitOfWork, committed))
    correction = VersionCorrection(edition="Bedrock")

    with pytest.raises(AuthorizationError):
        await service(actor=UserActor(account_id=55)).correct(1, correction)
    owner = ActingContext.direct(UserActor(account_id=1, is_bot_owner=True))
    corrected = await service(actor=owner.effective).correct(1, correction)

    assert corrected == VersionEntry(1, MinecraftVersion("Bedrock", 1, 21, 40))
    with pytest.raises(VersionNotFoundError):
        await service(actor=owner.effective).correct(2, correction)


async def test_version_service_resolves_ranges_and_newest_version() -> None:
    committed = CommittedState(FakeVersionRepository())
    committed.value.versions = [
        MinecraftVersion("Java", 1, 19, 0),
        MinecraftVersion("Java", 1, 19, 1),
        MinecraftVersion("Java", 1, 20, 0),
        MinecraftVersion("Java", 1, 21, 0),
    ]
    service = VersionService(uow_factory=partial(FakeVersionUnitOfWork, committed), actor=AnonymousActor())

    assert await service.newest("Java") == "Java 1.21.0"
    assert await service.resolve_spec("1.19 - 1.20, 1.21+") == [
        "Java 1.19.0",
        "Java 1.19.1",
        "Java 1.20.0",
        "Java 1.21.0",
    ]


@pytest.mark.parametrize("separator", ["~", "\uff5e", "\u2013", "\u2014", " - "])
async def test_version_ranges_accept_message_separators(separator: str) -> None:
    committed = CommittedState(FakeVersionRepository())
    committed.value.versions = [
        MinecraftVersion("Java", 1, 16, 4),
        MinecraftVersion("Java", 1, 16, 5),
        MinecraftVersion("Java", 1, 17, 0),
        MinecraftVersion("Java", 1, 17, 1),
        MinecraftVersion("Java", 1, 18, 0),
    ]
    service = VersionService(uow_factory=partial(FakeVersionUnitOfWork, committed), actor=AnonymousActor())

    assert await service.resolve_spec(f"Java 1.16.5{separator}1.17") == [
        "Java 1.16.5",
        "Java 1.17.0",
        "Java 1.17.1",
    ]
