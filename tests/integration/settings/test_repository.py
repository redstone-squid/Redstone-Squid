"""PostgreSQL coverage for settings updates using Discord server IDs."""

from collections.abc import AsyncGenerator, Mapping
from contextlib import nullcontext
from functools import partial

import pytest
from anyio import CancelScope, create_task_group, sleep
from sqlalchemy import delete, inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.actors import AnonymousActor, UserActor, WorkerActor
from squid.core.errors import InvalidStateError, ValidationError
from squid.core.permissions.application.services import PermissionService
from squid.core.persistence.base import Base
from squid.core.settings.application import SettingsService
from squid.core.settings.domain import Setting
from squid.core.settings.domain.guild import CHANNEL_FIELDS
from squid.core.settings.domain.runtime import RuntimeSettings
from squid.core.settings.infrastructure.repository import ensure_server_settings
from squid.core.settings.models import RuntimeSettingChange, ServerSetting
from tests.support.database import TEST_WORKER
from tests.support.runtime_edits import edit_runtime

_TABLES = [
    Base.metadata.tables[name]
    for name in (
        "edit_operations",
        "accounts",
        "discord_locale_preferences",
        "server_settings",
        "runtime_settings",
        "runtime_setting_changes",
    )
]


@pytest.fixture
async def settings_tables(async_engine: AsyncEngine) -> AsyncGenerator[None]:
    async with async_engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all, tables=_TABLES)
    try:
        yield
    finally:
        async with async_engine.begin() as connection:
            await connection.run_sync(Base.metadata.drop_all, tables=_TABLES)


@pytest.fixture
def service(
    settings_tables: None,
    async_session_factory: async_sessionmaker[AsyncSession],
) -> partial[SettingsService]:
    return partial(
        SettingsService,
        permissions=PermissionService(uow_factory=partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)),
        uow_factory=partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER),
    )


async def test_personal_locale_follows_discord_identity_across_servers(service: partial[SettingsService]) -> None:
    reader = service(actor=UserActor(discord_user_id=42))
    member = service(actor=UserActor(discord_user_id=42, guild_id=7, account_id=1))
    other = service(actor=UserActor(discord_user_id=43, guild_id=7))
    assert await reader.personal_locale() is None
    await reader.save_personal_locale("zh-CN")
    assert await member.personal_locale() == "zh-CN"
    assert await other.personal_locale() is None
    await member.save_personal_locale("en")
    with pytest.raises(ValidationError):
        await reader.save_personal_locale("unknown")
    assert await reader.personal_locale() == "en"
    await reader.save_personal_locale(None)
    assert await member.personal_locale() is None


async def _seed_channel(service: partial[SettingsService], server_id: int, setting: Setting, value: int | None) -> None:
    async with service(actor=TEST_WORKER.effective)._uow_factory() as uow:
        row = await uow.settings.get_or_create_for_update(server_id)
        setattr(row, CHANNEL_FIELDS[setting], value)
        await uow.commit()


async def _seed_locale(service: partial[SettingsService], server_id: int, locale: str | None) -> None:
    async with service(actor=TEST_WORKER.effective)._uow_factory() as uow:
        row = await uow.settings.get_or_create_for_update(server_id)
        row.locale = locale
        await uow.commit()


async def test_guild_remove_persists_membership_and_allows_rejoining(
    service: partial[SettingsService],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_channel(service, 123, "Vote", 1002)
    await service(actor=AnonymousActor()).guild_joined(123)

    await service(actor=AnonymousActor()).guild_removed(123)

    async with async_session_factory() as session:
        row = await session.get(ServerSetting, 123)
        assert row is not None
        assert row.in_server is False
        assert row.voting_channel_id == 1002

    await service(actor=AnonymousActor()).guild_joined(123)

    async with async_session_factory() as session:
        row = await session.get(ServerSetting, 123)
        assert row is not None
        assert row.in_server is True
        assert row.voting_channel_id == 1002


async def test_sync_presence_creates_missing_guilds_and_marks_absent_ones(
    service: partial[SettingsService],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    # 123 was left while offline, 456 is still present, 789 was joined while offline.
    await _seed_channel(service, 123, "Vote", 1002)
    await service(actor=AnonymousActor()).guild_joined(456)

    joined, left = await service(actor=AnonymousActor()).sync_presence([456, 789])

    assert (joined, left) == ([789], [123])
    async with async_session_factory() as session:
        rows = {row.server_id: row for row in (await session.scalars(select(ServerSetting))).all()}
    assert {server_id: row.in_server for server_id, row in rows.items()} == {123: False, 456: True, 789: True}
    assert rows[123].voting_channel_id == 1002
    assert await service(actor=AnonymousActor()).sync_presence([456, 789]) == ([], [])
    assert await service(actor=AnonymousActor()).sync_presence([123, 456, 789]) == ([123], [])


async def test_large_guild_sync_returns_only_changed_memberships(service: partial[SettingsService]) -> None:
    settings = service(actor=AnonymousActor())
    await settings.guild_joined(1)
    await settings.guild_joined(33_001)

    joined, left = await settings.sync_presence(range(33_000, 0, -1))

    assert joined == list(range(2, 33_001))
    assert left == [33_001]


async def test_ensure_server_settings_creates_only_missing_rows(
    service: partial[SettingsService],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_locale(service, 123, "fr")

    async with async_session_factory() as session, session.begin():
        created = await ensure_server_settings(session, [123, None, 456, 456])

    assert created == [456]
    assert await service(actor=AnonymousActor()).get_locale(123) == "fr"
    assert await service(actor=AnonymousActor()).get_all(456) == dict.fromkeys(
        ("Smallest", "Fastest", "First", "Builds", "Vote")
    )


async def test_forget_channels_clears_only_matching_settings(service: partial[SettingsService]) -> None:
    await _seed_channel(service, 123, "Vote", 1002)
    await _seed_channel(service, 123, "Builds", 1003)
    await _seed_channel(service, 123, "Fastest", 1004)

    assert await service(actor=AnonymousActor()).referenced_channels(123) == {1002, 1003, 1004}
    assert set(await service(actor=AnonymousActor()).forget_channels(123, {1002, 1004, 9999})) == {
        "Vote",
        "Fastest",
    }

    assert await service(actor=AnonymousActor()).referenced_channels(123) == {1003}
    assert await service(actor=AnonymousActor()).forget_channels(456, {1003}) == ()


async def test_locale_service_creates_missing_settings(service: partial[SettingsService]) -> None:
    await _seed_locale(service, 123, "fr")
    assert await service(actor=AnonymousActor()).get_locale(123) == "fr"


async def test_uow_commit_returns_loaded_detached_entities(
    service: partial[SettingsService],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    factory = partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)
    async with factory() as uow:
        settings = await uow.settings.get_or_create_for_update(123)
        settings.locale = "fr"
        assert inspect(settings).persistent
        await uow.commit()
    assert inspect(settings).detached
    assert settings.locale == "fr"
    settings.locale = "de"
    assert await service(actor=AnonymousActor()).get_locale(123) == "fr"


@pytest.mark.parametrize("raise_error", [False, True])
async def test_uow_exit_without_commit_rolls_back_all_rows(
    service: partial[SettingsService],
    async_session_factory: async_sessionmaker[AsyncSession],
    raise_error: bool,
) -> None:
    await _seed_channel(service, 123, "Vote", 1002)
    factory = partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)
    with pytest.raises(RuntimeError, match="abort") if raise_error else nullcontext():
        async with factory() as uow:
            first = await uow.settings.get_or_create_for_update(123)
            first.locale = "fr"
            first.voting_channel_id = 1003
            first.in_server = False
            # A second query autoflushes the first change without committing it.
            second = await uow.settings.get_or_create_for_update(456)
            second.locale = "de"
            if raise_error:
                raise RuntimeError("abort")
    assert await service(actor=AnonymousActor()).get_locale(123) is None
    assert await service(actor=AnonymousActor()).get(123, "Vote") == 1002
    assert await service(actor=AnonymousActor()).get_all(456) == {}
    async with factory() as uow:
        first = await uow.settings.get(123)
        assert first is not None
        assert first.in_server


async def test_uow_commit_is_terminal_and_scope_cannot_be_reused(
    settings_tables: None,
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    uow = SqlAlchemyUnitOfWork(async_session_factory, TEST_WORKER)
    with pytest.raises(InvalidStateError):
        await uow.commit()
    async with uow:
        writer = uow.settings
        await writer.get_or_create_for_update(123)
        await uow.commit()
        with pytest.raises(InvalidStateError):
            await writer.get_or_create_for_update(456)
        with pytest.raises(InvalidStateError):
            await uow.commit()
    with pytest.raises(InvalidStateError):
        await writer.get_or_create_for_update(456)
    with pytest.raises(InvalidStateError):
        async with uow:
            pytest.fail("scope was reused")


async def test_cancelled_uow_rolls_back_and_releases_its_connection(
    service: partial[SettingsService],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    factory = partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)
    with CancelScope() as scope:
        async with factory() as uow:
            settings = await uow.settings.get_or_create_for_update(123)
            settings.locale = "fr"
            scope.cancel()
            await sleep(0)
    assert scope.cancelled_caught
    async with factory() as uow:
        settings = await uow.settings.get_or_create_for_update(123)
        assert settings.locale is None
        settings.locale = "de"
        await uow.commit()
    assert await service(actor=AnonymousActor()).get_locale(123) == "de"


async def test_concurrent_first_writes_preserve_different_settings(service: partial[SettingsService]) -> None:
    async with create_task_group() as tasks:
        tasks.start_soon(_seed_locale, service, 123, "fr")
        tasks.start_soon(_seed_channel, service, 123, "Vote", 1003)
        tasks.start_soon(service(actor=WorkerActor(worker_name="guild-join")).guild_joined, 123)
    assert await service(actor=AnonymousActor()).get_locale(123) == "fr"
    assert await service(actor=AnonymousActor()).get(123, "Vote") == 1003


async def test_failed_commit_rolls_back_and_finishes_the_uow(
    service: partial[SettingsService],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_channel(service, 123, "Smallest", 1001)
    await _seed_channel(service, 456, "Smallest", 1002)
    factory = partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)
    async with factory() as uow:
        settings = await uow.settings.get_or_create_for_update(456)
        settings.locale = "fr"
        # This channel already belongs to server 123, so the uniqueness constraint rejects the commit.
        settings.smallest_channel_id = 1001
        with pytest.raises(IntegrityError):
            await uow.commit()
        with pytest.raises(InvalidStateError):
            await uow.commit()
    assert await service(actor=AnonymousActor()).get_locale(456) is None
    assert await service(actor=AnonymousActor()).get(456, "Smallest") == 1002


async def test_exception_after_commit_does_not_undo_the_commit(
    service: partial[SettingsService],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    factory = partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)

    async def commit_then_fail() -> None:
        async with factory() as uow:
            settings = await uow.settings.get_or_create_for_update(123)
            settings.locale = "fr"
            await uow.commit()
            raise RuntimeError("after commit")

    with pytest.raises(RuntimeError, match="after commit"):
        await commit_then_fail()
    assert await service(actor=AnonymousActor()).get_locale(123) == "fr"


async def test_channel_reads_and_clears_preserve_missing_server_semantics(service: partial[SettingsService]) -> None:
    assert await service(actor=AnonymousActor()).get_all(789) == {}
    await service(actor=AnonymousActor()).guild_removed(789)
    assert await service(actor=AnonymousActor()).get_all(789) == {}
    await _seed_channel(service, 123, "Vote", 1001)
    await service(actor=AnonymousActor()).guild_joined(456)
    assert await service(actor=AnonymousActor()).publication_settings(iter([123, 456, 789]), "Vote") == {
        123: (1001, None),
        456: (None, None),
    }
    assert await service(actor=AnonymousActor()).publication_settings([], "Vote") == {}
    assert await service(actor=AnonymousActor()).get(789, "Vote") is None
    await _seed_channel(service, 123, "Vote", None)
    assert await service(actor=AnonymousActor()).get_all(123) == {
        "Smallest": None,
        "Fastest": None,
        "First": None,
        "Builds": None,
        "Vote": None,
    }
    assert await service(actor=AnonymousActor()).get_all(789) == {}


@pytest.fixture
async def actor_account_id(
    settings_tables: None,
    async_session_factory: async_sessionmaker[AsyncSession],
) -> int:
    async with async_session_factory() as session:
        account = Account()
        session.add(account)
        await session.commit()
        return account.id


async def test_runtime_edits_persist_and_audit_atomically(
    actor_account_id: int,
    service: partial[SettingsService],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    assert (await service(actor=AnonymousActor()).get_runtime()).welcome_forward_chance == 0.1
    await edit_runtime(
        service(actor=TEST_WORKER.effective), {"welcome_forward_chance": 0.75}, actor_account_id=actor_account_id
    )
    fresh = SettingsService(
        permissions=PermissionService(uow_factory=partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)),
        uow_factory=partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER),
        actor=AnonymousActor(),
    )
    assert (await fresh.get_runtime()).welcome_forward_chance == 0.75
    with pytest.raises(ValidationError):
        await edit_runtime(fresh, {"welcome_forward_chance": 2}, actor_account_id=actor_account_id)
    assert (await fresh.get_runtime()).welcome_forward_chance == 0.75
    async with async_session_factory() as session:
        changes = (await session.scalars(select(RuntimeSettingChange))).all()
        assert len(changes) == 1
        assert changes[0].actor_account_id == actor_account_id
        assert changes[0].before["welcome_forward_chance"] == 0.1
        assert changes[0].after["welcome_forward_chance"] == 0.75


async def test_runtime_defaults_are_seeded_only_once(
    service: partial[SettingsService],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    first = SettingsService(
        permissions=PermissionService(uow_factory=partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)),
        uow_factory=partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER),
        runtime_defaults=RuntimeSettings(welcome_channel_id=987),
        actor=AnonymousActor(),
    )
    assert (await first.get_runtime()).welcome_channel_id == 987
    assert (await service(actor=AnonymousActor()).get_runtime()).welcome_channel_id == 987


async def test_concurrent_runtime_patches_preserve_unrelated_values(
    service: partial[SettingsService],
    actor_account_id: int,
) -> None:
    async def change(values: Mapping[str, object]) -> None:
        await edit_runtime(service(actor=TEST_WORKER.effective), values, actor_account_id=actor_account_id)

    async with create_task_group() as group:
        group.start_soon(change, {"welcome_forward_chance": 0.8})
        group.start_soon(change, {"notification_retention_days": 30})
    settings = await service(actor=AnonymousActor()).get_runtime()
    assert settings.welcome_forward_chance == 0.8
    assert settings.notification_retention_days == 30


async def test_deleting_actor_preserves_settings_audit(
    service: partial[SettingsService],
    actor_account_id: int,
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await edit_runtime(
        service(actor=TEST_WORKER.effective), {"welcome_enabled": False}, actor_account_id=actor_account_id
    )
    async with async_session_factory() as session:
        await session.execute(delete(Account).where(Account.id == actor_account_id))
        await session.commit()
    async with async_session_factory() as session:
        audit = (await session.scalars(select(RuntimeSettingChange))).one()
        assert audit.actor_account_id is None
        assert audit.after["welcome_enabled"] is False
