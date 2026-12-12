"""Version catalog transactions against PostgreSQL."""

from functools import partial

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.actors import ActingContext, AnonymousActor, UserActor
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.release_claims import BuildCompatibility, EditionClaims, ReleaseClaim
from squid.core.builds.models import BuildCompatibleVersion, BuildVersion, Door
from squid.core.errors import ConflictError, InvalidStateError
from squid.core.versions.application.services import VersionService
from squid.core.versions.domain import MinecraftVersion, VersionCorrection
from squid.core.versions.errors import InvalidVersionError, VersionExistsError, VersionInUseError, VersionNotFoundError
from squid.core.versions.models import Version
from tests.support.build_edits import build_edit_session
from tests.support.database import TEST_WORKER

OWNER = ActingContext.direct(UserActor(account_id=1, is_bot_owner=True))


async def test_version_service_commits_and_lists_versions_in_numeric_order(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    service = partial(VersionService, uow_factory=partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER))
    newer = await service(actor=UserActor(account_id=1, is_bot_owner=True)).add("99.10.0")
    older = await service(actor=UserActor(account_id=1, is_bot_owner=True)).add("99.2.0")
    bedrock = await service(actor=UserActor(account_id=1, is_bot_owner=True)).add("99.3.0", edition="Bedrock")

    assert (await service(actor=AnonymousActor()).list_versions("Java"))[-2:] == [older, newer]
    assert await service(actor=AnonymousActor()).newest("Java") == "Java 99.10.0"
    assert bedrock in await service(actor=AnonymousActor()).list_all()
    assert bedrock not in await service(actor=AnonymousActor()).list_versions("Java")
    assert await service(actor=AnonymousActor()).resolve_spec("99.2 - 99.10") == [
        "Java 99.2.0",
        "Java 99.10.0",
    ]

    with pytest.raises(InvalidVersionError):
        await service(actor=UserActor(account_id=1, is_bot_owner=True)).add("40000.0.0")
    assert await service(actor=AnonymousActor()).newest("Java") == "Java 99.10.0"


async def test_uncommitted_versions_roll_back_after_autoflush(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    version = MinecraftVersion("Java", 99, 1, 0)
    async with factory() as uow:
        repository = uow.versions
        await repository.add(version)
        assert version in [entry.version for entry in await repository.list("Java")]

    async with factory() as uow:
        assert version not in [entry.version for entry in await uow.versions.list("Java")]
    with pytest.raises(InvalidStateError):
        await repository.add(version)


async def test_data_version_lookups_use_shared_catalogue(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with migrated_session_factory() as session:
        session.add_all(
            [
                Version(edition="Java", label="99.2.0", sort_order=9900200, data_version=99002),
                Version(edition="Java", label="99.1.0", sort_order=9900100, data_version=99002),
                Version(edition="Bedrock", label="99.1.0", sort_order=9900100),
            ]
        )
        await session.commit()

    service = VersionService(
        uow_factory=partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER),
        actor=AnonymousActor(),
    )
    assert await service.data_version_for("Java 99.2.0") == 99002
    assert await service.label_for_data_version(99002) == "Java 99.1.0"
    assert await service.data_version_for("Bedrock 99.1.0") is None
    assert await service.data_version_for("Java 99.99.0") is None
    assert await service.data_version_for("not a version") is None
    assert await service.label_for_data_version(99999) is None


async def test_a_correction_keeps_the_entry_that_builds_refer_to(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    service = VersionService(
        uow_factory=partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER), actor=OWNER.effective
    )
    mistaken = await service.add("99.21.40")
    await service.add("99.21.41")
    async with build_edit_session(migrated_session_factory) as session:
        account = Account()
        session.add(account)
        await session.flush()
        session.add(
            Door(
                submitter_account_id=account.id,
                submission_status=BuildStatus.APPROVED,
                orientation="Door",
                door_width=2,
                door_height=2,
                width=4,
                height=4,
                depth=2,
                build_versions=[BuildVersion(version_id=mistaken.id)],
            )
        )

    with pytest.raises(VersionInUseError):
        await service.delete(mistaken.id)
    with pytest.raises(VersionExistsError):
        await service.correct(mistaken.id, VersionCorrection(patch=41))

    corrected = await service.correct(mistaken.id, VersionCorrection(edition="Bedrock", data_version=99))

    assert corrected.id == mistaken.id
    assert str(corrected) == "Bedrock 99.21.40"
    assert corrected.data_version == 99
    assert corrected in await service.list_versions("Bedrock")


async def test_correcting_a_claim_endpoint_updates_its_build_and_preserves_range_order(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    service = VersionService(
        uow_factory=partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER), actor=OWNER.effective
    )
    first = await service.add("99.21.40")
    last = await service.add("99.21.42")
    await service.add("99.21.40", edition="Bedrock")
    declaration = BuildCompatibility(
        (
            EditionClaims("Java", (ReleaseClaim("between", "99.21.40", "99.21.42"),)),
            EditionClaims("Bedrock", (ReleaseClaim("exact", "99.21.40"),)),
        )
    )
    async with build_edit_session(migrated_session_factory) as session:
        account = Account()
        session.add(account)
        await session.flush()
        door = Door(
            submitter_account_id=account.id,
            submission_status=BuildStatus.APPROVED,
            orientation="Door",
            door_width=2,
            door_height=2,
            width=4,
            height=4,
            depth=2,
            release_declaration=declaration.to_json(),
            build_versions=[BuildVersion(version_id=first.id), BuildVersion(version_id=last.id)],
        )
        session.add(door)
        await session.flush()
        build_id = door.id

    corrected = await service.correct(first.id, VersionCorrection(label="99.21.41"))
    assert corrected.id == first.id
    assert last.version.position is not None
    with pytest.raises(ConflictError, match="reverses a build's release range"):
        await service.correct(first.id, VersionCorrection(sort_order=last.version.position + 1))
    with pytest.raises(ConflictError, match="edition or release series"):
        await service.correct(last.id, VersionCorrection(edition="Bedrock"))
    with pytest.raises(ConflictError, match="edition or release series"):
        await service.correct(last.id, VersionCorrection(label="Beta 99.21.42"))

    async with migrated_session_factory() as session:
        saved = await session.get(Door, build_id)
        assert saved is not None
        assert saved.compatibility == BuildCompatibility(
            (
                EditionClaims("Java", (ReleaseClaim("between", "99.21.41", "99.21.42"),)),
                EditionClaims("Bedrock", (ReleaseClaim("exact", "99.21.40"),)),
            )
        )
        declared = set(
            await session.scalars(
                select(BuildCompatibleVersion.version_id).where(
                    BuildCompatibleVersion.build_id == build_id, BuildCompatibleVersion.origin == "declared"
                )
            )
        )
        assert {first.id, last.id} <= declared


async def test_an_unused_entry_can_be_deleted_once(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    service = VersionService(
        uow_factory=partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER), actor=OWNER.effective
    )
    entry = await service.add("99.30.0")

    await service.delete(entry.id)

    assert entry not in await service.list_versions("Java")
    with pytest.raises(VersionNotFoundError):
        await service.delete(entry.id)
    await service.add("99.31.0")
    with pytest.raises(VersionExistsError):
        await service.add("99.31.0")


async def test_beta_releases_have_their_own_names_order_and_ranges(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    service = VersionService(
        uow_factory=partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER),
        actor=UserActor(account_id=1, is_bot_owner=True),
    )
    release = await service.add("1.7.3")
    betas = [entry for entry in await service.list_versions("Java") if entry.version.release_kind == "beta"]
    assert len(betas) == 29
    assert str(betas[0]) == "Java Beta 1.0"
    assert str(betas[-1]) == "Java Beta 1.8.1"
    assert betas[-1].released_at == Instant.parse_iso("2011-09-15T00:00:00Z")
    beta = next(entry for entry in betas if str(entry) == "Java Beta 1.7.3")
    assert beta.id != release.id
    assert await service.resolve_spec("Java Beta 1.7.3+") == [
        "Java Beta 1.7.3",
        "Java Beta 1.8",
        "Java Beta 1.8.1",
    ]
    assert await service.resolve_spec("Java 1.7.3") == [str(release)]
    assert await service.resolve_spec("Java Beta 1.7.3+, !Beta 1.8") == ["Java Beta 1.7.3", "Java Beta 1.8.1"]
    assert await service.data_version_for("Java Beta 1.7.3") is None


async def test_automatic_catalogue_positions_use_the_last_available_integer_then_report_conflict(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    service = VersionService(
        uow_factory=partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER), actor=OWNER.effective
    )
    await service.add("99.1.0", sort_order=2**31 - 2)
    last = await service.add("99.2.0")
    assert last.version.position == 2**31 - 1

    with pytest.raises(ConflictError, match="catalogue position"):
        await service.add("99.3.0")
