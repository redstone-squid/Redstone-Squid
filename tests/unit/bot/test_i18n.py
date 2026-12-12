"""Bot locale resolution and translation tests."""

from dataclasses import dataclass, fields
from functools import partial
from typing import Any, cast
from unittest.mock import AsyncMock, create_autospec, patch

import discord
import pytest

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid.bot import i18n as bot_i18n
from squid.bot.i18n import localization_for, localization_resolver, resolve_locale
from squid.bot.ui import CHROME
from squid.core.permissions.application.services import PermissionService
from squid.core.settings.application import SettingsService
from squid.core.settings.models import ServerSetting
from squid_ui.chrome import Chrome
from squid_ui.ext.discord.testing import InteractionHarness
from tests.support.database import TEST_WORKER
from tests.support.discord import FakeClient
from tests.support.services import bot_application
from tests.support.settings import FakeSettingsUnitOfWork, settings_state


def _settings_service(locale: str | None = None) -> SettingsService:
    rows = settings_state({1: ServerSetting(server_id=1, locale=locale)})
    return SettingsService(
        permissions=create_autospec(PermissionService, instance=True),
        uow_factory=partial(FakeSettingsUnitOfWork, rows),
        actor=TEST_WORKER.effective,
    )


@dataclass(frozen=True)
class Guild:
    id: int
    preferred_locale: discord.Locale


@dataclass(frozen=True)
class Author:
    id: int


@dataclass(frozen=True)
class InteractionSource:
    guild: Guild | None
    guild_locale: discord.Locale | None
    locale: discord.Locale
    interaction: None = None
    user: Author = Author(7)


@dataclass(frozen=True)
class ContextSource:
    bot: object
    author: Author
    guild: Guild | None
    interaction: None = None
    send: Any = None


@dataclass(frozen=True)
class MessageSource:
    guild: Guild | None
    author: Author = Author(7)


def _make_guild(guild_id: int | None, preferred_locale: discord.Locale = discord.Locale.american_english):
    if guild_id is None:
        return None
    return Guild(id=guild_id, preferred_locale=preferred_locale)


def _make_interaction(
    *,
    guild_id: int | None = 1,
    guild_locale: discord.Locale | None = None,
    locale: discord.Locale = discord.Locale.american_english,
) -> discord.Interaction[discord.Client]:
    return cast(
        "discord.Interaction[discord.Client]",
        InteractionSource(
            guild=_make_guild(guild_id),
            guild_locale=guild_locale,
            locale=locale,
            interaction=None,
        ),
    )


@pytest.mark.parametrize(
    ("private", "preference", "expected"),
    [
        (True, "zh-CN", "zh-CN"),
        (True, None, "en"),
        (False, "en", "zh-CN"),
    ],
)
async def test_personal_language_only_applies_to_private_responses(
    private: bool,
    preference: str | None,
    expected: str,
) -> None:
    service = create_autospec(SettingsService, instance=True)
    service.personal_locale = AsyncMock(return_value=preference)
    client = FakeClient.serving(bot_application(settings=service))
    runtime = sd.install(
        client,
        sd.Config(
            localization=AsyncMock(return_value=localization_for("zh-CN")),
            personal_localization=bot_i18n.personal_localization,
        ),
    )
    interaction = InteractionHarness(client=client)
    try:
        request = await sd.request(interaction.source)
        await request.defer("private" if private else "public")
        await request.respond(sl.paragraph(bot_i18n.CHROME.cancel))
        assert service.personal_locale.await_count == int(private)
        assert ("取消" in str(interaction.edits[0].kwargs["view"].to_components())) == (expected == "zh-CN")
    finally:
        await runtime.close()


def test_localization_for_builds_the_negotiated_catalogue() -> None:
    localization = localization_for("zh-CN")
    assert localization.locale == "zh-CN"
    assert any("取消" in resource for resource in localization.resources)
    assert localization.source_resources


@pytest.mark.asyncio
async def test_localization_resolver_uses_the_installed_bot_settings() -> None:
    service = _settings_service(locale="zh-CN")
    client = FakeClient.serving(bot_application(settings=service))
    runtime = sd.install(cast(discord.Client, client), sd.Config(localization=localization_resolver))
    context = cast(
        "object",
        ContextSource(
            bot=client,
            author=Author(id=7),
            guild=_make_guild(1),
        ),
    )

    localization = await localization_resolver(context)  # type: ignore[arg-type]
    await runtime.close()

    assert localization.locale == "zh-CN"


@pytest.mark.asyncio
async def test_resolve_locale_prefers_guild_override() -> None:
    service = _settings_service(locale="zh-CN")
    interaction = _make_interaction(guild_locale=discord.Locale.american_english)

    assert await resolve_locale(interaction, FakeClient.serving(bot_application(settings=service))) == "zh-CN"


@pytest.mark.parametrize("override", [None, "zh-CN"])
async def test_locale_cache_skips_open_and_preserves_per_interaction_fallback(override: str | None) -> None:
    client = FakeClient.serving(bot_application(settings=_settings_service(locale=override)))
    english = _make_interaction(locale=discord.Locale.american_english)
    chinese = _make_interaction(locale=discord.Locale.chinese)
    with patch.object(client, "open", wraps=client.open) as opened:
        assert await resolve_locale(english, client) == (override or "en")
        assert await resolve_locale(chinese, client) == "zh-CN"
        opened.assert_called_once()
        client.guild_locales.invalidate(1)
        await resolve_locale(chinese, client)
        assert opened.call_count == 2


@pytest.mark.asyncio
async def test_resolve_locale_falls_back_to_guild_locale() -> None:
    service = _settings_service(locale=None)
    interaction = _make_interaction(guild_locale=discord.Locale.chinese)

    assert await resolve_locale(interaction, FakeClient.serving(bot_application(settings=service))) == "zh-CN"


@pytest.mark.asyncio
async def test_resolve_locale_falls_back_to_user_locale() -> None:
    service = _settings_service(locale=None)
    interaction = _make_interaction(guild_locale=None, locale=discord.Locale.chinese)

    assert await resolve_locale(interaction, FakeClient.serving(bot_application(settings=service))) == "zh-CN"


@pytest.mark.asyncio
async def test_resolve_locale_defaults_when_no_guild() -> None:
    service = _settings_service()
    interaction = _make_interaction(guild_id=None, locale=discord.Locale.french)

    assert await resolve_locale(interaction, FakeClient.serving(bot_application(settings=service))) == "en"


@pytest.mark.asyncio
async def test_resolve_locale_context_without_interaction_falls_back_to_guild_preferred_locale() -> None:
    service = _settings_service()
    ctx = cast(
        "object",
        MessageSource(guild=_make_guild(1, preferred_locale=discord.Locale.chinese)),
    )

    assert await resolve_locale(ctx, FakeClient.serving(bot_application(settings=service))) == "zh-CN"  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_resolve_locale_message_falls_back_to_guild_preferred_locale() -> None:
    service = _settings_service()
    message = cast(
        "discord.Message",
        MessageSource(guild=_make_guild(1, preferred_locale=discord.Locale.chinese)),
    )

    assert await resolve_locale(message, FakeClient.serving(bot_application(settings=service))) == "zh-CN"


@pytest.mark.asyncio
async def test_resolve_locale_message_without_guild_defaults() -> None:
    service = _settings_service()
    message = cast("discord.Message", MessageSource(guild=None))

    assert await resolve_locale(message, FakeClient.serving(bot_application(settings=service))) == "en"


def test_bot_supplies_every_chrome_label() -> None:
    defaults = Chrome()
    for field in fields(Chrome):
        assert getattr(CHROME, field.name) != getattr(defaults, field.name), field.name


async def test_command_translator_resolves_application_chrome(monkeypatch: pytest.MonkeyPatch) -> None:
    snapshot = sl.text.Localization("zh-CN", ("command-dev-ui-help = 打开仪表盘。",))
    monkeypatch.setattr(bot_i18n, "localization_for", lambda _locale: snapshot)
    translated = await bot_i18n.SquidAppCommandTranslator().translate(
        discord.app_commands.locale_str("Open the dashboard", chrome_field="dev_ui_help"),
        discord.Locale.chinese,
        cast(discord.app_commands.TranslationContext, None),
    )
    assert translated == "打开仪表盘。"
