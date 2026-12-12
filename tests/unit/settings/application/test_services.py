"""Settings application service tests."""

from functools import partial
from unittest.mock import Mock, create_autospec

import pytest

from squid.core.actors import ActingContext, AnonymousActor, UserActor
from squid.core.cache import TtlCache
from squid.core.errors import AuthorizationError
from squid.core.permissions.application.services import PermissionService
from squid.core.permissions.domain.catalogue import SETTINGS_RUNTIME_EDIT, SETTINGS_RUNTIME_VIEW
from squid.core.settings.application import SettingsService
from squid.core.settings.models import ServerSetting
from tests.support.settings import FakeSettingsUnitOfWork, settings_state


async def test_membership_changes_commit_without_clearing_settings() -> None:
    committed = settings_state()
    service = SettingsService(
        permissions=create_autospec(PermissionService, instance=True),
        uow_factory=partial(FakeSettingsUnitOfWork, committed),
        actor=AnonymousActor(),
    )
    await service.guild_removed(1)
    assert committed.value == {}
    await service.guild_joined(1)
    assert committed.value[1].in_server
    committed.value[1].locale = "fr"
    await service.guild_removed(1)
    assert not committed.value[1].in_server
    assert committed.value[1].locale == "fr"
    await service.guild_joined(1)
    assert committed.value[1].in_server
    assert committed.value[1].locale == "fr"


async def test_reads_preserve_missing_server_semantics() -> None:
    committed = settings_state(
        {1: ServerSetting(server_id=1, voting_channel_id=123, locale="fr"), 2: ServerSetting(server_id=2)}
    )
    service = SettingsService(
        permissions=create_autospec(PermissionService, instance=True),
        uow_factory=partial(FakeSettingsUnitOfWork, committed),
        actor=AnonymousActor(),
    )
    assert await service.publication_settings(iter([1, 2, 3]), "Vote") == {
        1: (123, "fr"),
        2: (None, None),
    }
    assert await service.get(3, "Vote") is None
    assert await service.get_locale(3) is None
    assert await service.get_all(3) == {}
    assert await service.get_all(1) == {
        "Smallest": None,
        "Fastest": None,
        "First": None,
        "Builds": None,
        "Vote": 123,
    }
    assert set(committed.value) == {1, 2}


@pytest.mark.parametrize("editing", [False, True])
async def test_reading_a_runtime_revision_checks_permission_before_persisting_defaults(editing: bool) -> None:
    permissions = create_autospec(PermissionService, instance=True)
    permissions.require.side_effect = AuthorizationError
    factory = Mock()
    settings = partial(SettingsService, uow_factory=factory, permissions=permissions)
    context = ActingContext.direct(UserActor(account_id=42))
    with pytest.raises(AuthorizationError):
        await settings(actor=context.effective).runtime_snapshot(for_edit=editing)
    permissions.require.assert_awaited_once_with(
        context.effective, SETTINGS_RUNTIME_EDIT if editing else SETTINGS_RUNTIME_VIEW
    )
    factory.assert_not_called()


async def test_catalogue_reads_share_metadata_across_actor_services() -> None:
    factory = Mock(wraps=partial(FakeSettingsUnitOfWork, settings_state()))
    settings = partial(
        SettingsService,
        uow_factory=factory,
        permissions=create_autospec(PermissionService, instance=True),
        baselines=TtlCache(ttl_seconds=30),
    )
    guest = settings(actor=AnonymousActor())
    member = settings(actor=UserActor(discord_user_id=123))
    assert await guest.effective_baseline() is None
    assert await member.effective_baseline(shared=True) is None
    factory.assert_called_once()

    # A private Discord read looks up only the actor's current choice. The browser already has it.
    assert await member.effective_baseline() is None
    assert await member.resolve_baseline(()) is None
    assert factory.call_count == 2

    # A queued post refresh must see changes made by another process during the cache window.
    assert await member.published_baseline() is None
    assert factory.call_count == 3
