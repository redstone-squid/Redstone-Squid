"""The version catalogue screen."""

from dataclasses import dataclass
from typing import Any, cast, override

import pytest
from whenever import Instant

from squid.bot.utils.permissions import Grants
from squid.bot.version_tracking_cog import VersionScreen
from squid.core.permissions.domain import PermissionNode
from squid.core.permissions.domain.catalogue import VERSION_ENTRY_CREATE
from squid.core.versions.application import VersionService
from squid.core.versions.domain import Edition, MinecraftVersion, VersionEntry
from squid_ui.testing import RecordingResponder, labels, submit, submit_event
from tests.support.discord import FakeClient
from tests.support.services import bot_application

pytestmark = pytest.mark.usefixtures("discord_screen_context")


class VersionRecorder(VersionService):
    def __init__(self) -> None:
        self.list_calls = 0
        self.add_calls: list[tuple[str, Edition | None, bool]] = []

    @override
    async def list_all(self) -> list[VersionEntry]:
        self.list_calls += 1
        return [
            VersionEntry(1, MinecraftVersion("Java", 1, 20, 0)),
            VersionEntry(2, MinecraftVersion("Java", 1, 21, 0)),
            VersionEntry(3, MinecraftVersion("Bedrock", 1, 21, 90)),
        ]

    @override
    async def add(
        self,
        version_string: str,
        *,
        edition: Edition | None = None,
        released_at: Instant | None = None,
        breaks_compatibility: bool = False,
        sort_order: int | None = None,
    ) -> VersionEntry:
        self.add_calls.append((version_string, edition, breaks_compatibility))
        return VersionEntry(1, MinecraftVersion("Java", 1, 22, 0))


class Authorizer:
    def __init__(self, allowed: bool) -> None:
        self.allowed = allowed
        self.calls = 0

    async def __call__(self, _node: PermissionNode) -> bool:
        self.calls += 1
        return self.allowed


@dataclass(frozen=True)
class ScreenHarness:
    screen: VersionScreen
    versions: VersionRecorder
    authorizer: Authorizer


def make_screen(*, allowed: bool = True) -> ScreenHarness:
    versions = VersionRecorder()
    authorizer = Authorizer(allowed)
    return ScreenHarness(
        VersionScreen(
            FakeClient.serving(bot_application(versions=versions)),
            grants=Grants(frozenset({VERSION_ENTRY_CREATE} if allowed else ()), authorizer),
        ),
        versions,
        authorizer,
    )


async def test_version_catalogue_loads_both_editions_into_a_browser() -> None:
    harness = make_screen()
    screen = harness.screen
    await screen.on_load()

    assert screen._browser is not None
    assert [item.version.edition for item in cast(Any, screen._browser.source).items] == ["Java", "Java", "Bedrock"]
    assert "Add version" in labels(screen.render())


async def test_creation_rechecks_permission_and_refreshes() -> None:
    harness = make_screen()
    screen = harness.screen
    await screen.on_load()
    responder = RecordingResponder()

    await submit(
        screen, "add-version", {"edition": "Java", "version": "1.22", "breaks_compatibility": True}, responder=responder
    )

    assert harness.versions.add_calls == [("1.22", "Java", True)]
    assert harness.versions.list_calls == 2
    assert harness.authorizer.calls == 1
    assert len(responder.notices) == 1


async def test_revoked_creation_permission_prevents_the_write() -> None:
    harness = make_screen(allowed=False)
    responder = RecordingResponder()

    await harness.screen._add(
        # The control is intentionally absent when initial authorization fails; drive the handler
        # with the public event factory to verify the mandatory authorization recheck.
        submit_event({"edition": "Java", "version": "1.22"}, responder=responder)
    )

    assert harness.versions.add_calls == []
    assert harness.authorizer.calls == 1
    assert len(responder.notices) == 1
