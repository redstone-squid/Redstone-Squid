"""Server settings application services."""

from collections.abc import Collection, Iterable, Mapping, Sequence
from functools import partial
from typing import cast
from zoneinfo import ZoneInfo

from squid.core.actors import Actor, UserActor
from squid.core.cache import TtlCache
from squid.core.catalogue.domain.baseline import BaselinePreferences, TitleBaseline
from squid.core.errors import ValidationError
from squid.core.i18n import SUPPORTED_LOCALES
from squid.core.permissions.application.services import PermissionService
from squid.core.permissions.domain.catalogue import (
    PERM_SUBJECT_INSPECT,
    SETTINGS_RUNTIME_EDIT,
    SETTINGS_RUNTIME_VIEW,
)
from squid.core.settings.application.discord import (
    DiscordChannel,
    DiscordGuild,
    DiscordRole,
    RuntimeDiscordReferences,
)
from squid.core.settings.application.edits import guild_snapshot
from squid.core.settings.application.ports import GuildSettingsUnitOfWork
from squid.core.settings.domain import Setting, SettingOptions
from squid.core.settings.domain.guild import CHANNEL_FIELDS, GuildSettings
from squid.core.settings.domain.runtime import RuntimeSettings
from squid.core.times import parse_named_zone, parse_zone
from squid.core.unit_of_work import UnitOfWorkFactory


class SettingsService:
    """Read and update server settings in short transactions."""

    def __init__(
        self,
        *,
        uow_factory: UnitOfWorkFactory[GuildSettingsUnitOfWork],
        permissions: PermissionService,
        runtime_defaults: RuntimeSettings | None = None,
        discord: RuntimeDiscordReferences | None = None,
        actor: Actor,
        baselines: TtlCache[None, BaselinePreferences] | None = None,
    ) -> None:
        self._baselines = baselines or TtlCache(ttl_seconds=30)
        self._actor = actor
        self._uow_factory = uow_factory
        self._permissions = permissions
        self._runtime_defaults = runtime_defaults or RuntimeSettings()
        self._discord = discord or RuntimeDiscordReferences(None, owner_guild_id=None)

    async def get_runtime(self) -> RuntimeSettings:
        """Read current settings, persisting initial defaults on first use."""
        async with self._uow_factory() as uow:
            row = await uow.settings.runtime(self._runtime_defaults)
            result = RuntimeSettings.model_validate(row)
            await uow.commit()
            return result

    async def personal_locale(self) -> str | None:
        """Return the reader's Discord override, or None to follow their client."""
        discord_id = self._actor.require_discord_user_id()
        async with self._uow_factory() as uow:
            return await uow.settings.discord_locale(discord_id)

    async def save_personal_locale(self, locale: str | None) -> None:
        discord_id = self._actor.require_discord_user_id()
        if locale is not None and locale not in SUPPORTED_LOCALES:
            message = "Choose a supported bot language."
            raise ValidationError(message)
        async with self._uow_factory() as uow:
            await uow.settings.save_discord_locale(discord_id, locale)
            await uow.commit()

    async def time_zone(self) -> str | None:
        """Return the IANA zone the person chose, or None if they haven't."""
        account_id = self._actor.account_id if isinstance(self._actor, UserActor) else None
        if account_id is None:
            return None
        async with self._uow_factory() as uow:
            return await uow.settings.time_zone(account_id)

    async def save_time_zone(self, zone: str | None) -> str | None:
        """Save a zone written as `parse_named_zone` accepts and return its IANA name. None clears it."""
        account_id = self._actor.require_account_id()
        name = None if zone is None else parse_named_zone(zone)
        async with self._uow_factory() as uow:
            await uow.settings.save_time_zone(account_id, name)
            await uow.commit()
        return name

    async def remember_time_zone(self, zone: str) -> None:
        """Save a zone used elsewhere unless the person already has one.

        Offsets are skipped, and so is UTC, which forms fill in by default.
        """
        account_id = self._actor.require_account_id()
        used = parse_zone(zone)
        if not isinstance(used, ZoneInfo) or used.key == "UTC":
            return
        async with self._uow_factory() as uow:
            if await uow.settings.time_zone(account_id) is None:
                await uow.settings.save_time_zone(account_id, used.key)
                await uow.commit()

    async def effective_baseline(self, *, shared: bool = False) -> TitleBaseline | None:
        """Resolve the title baseline for display, ignoring retired restrictions."""
        selection = None
        if not shared and isinstance(self._actor, UserActor):
            async with self._uow_factory() as uow:
                selection = await uow.settings.title_preference(self._actor.account_id, self._actor.discord_user_id)
        return await self.resolve_baseline(selection)

    async def resolve_baseline(self, selection: tuple[int, ...] | None) -> TitleBaseline | None:
        """Resolve a known selection against the process's cached catalogue defaults and wording."""
        if selection == ():
            return None
        shared = await self._baselines.get(None, partial(self.baseline_preferences, shared=True))
        return shared.resolve(selection)

    async def published_baseline(self) -> TitleBaseline | None:
        """Read current wording so a durable refresh cannot publish a stale default."""
        async with self._uow_factory() as uow:
            runtime = await uow.settings.runtime(self._runtime_defaults)
            ids = runtime.title_baseline
            options = await uow.settings.baseline_options(ids) if ids else ()
            await uow.commit()
            return TitleBaseline(options) if options else None

    async def baseline_preferences(self, *, shared: bool = False) -> BaselinePreferences:
        async with self._uow_factory() as uow:
            runtime = await uow.settings.runtime(self._runtime_defaults)
            selection = None
            if not shared and isinstance(self._actor, UserActor):
                selection = await uow.settings.title_preference(self._actor.account_id, self._actor.discord_user_id)
            options = await uow.settings.baseline_options()
            result = BaselinePreferences(options, selection, runtime.title_baseline)
            await uow.commit()
            return result

    async def save_title_preference(self, selection: tuple[int, ...] | None) -> None:
        actor = self._actor.require_user()
        async with self._uow_factory() as uow:
            if selection is not None:
                selection = tuple(sorted(set(selection)))
            if selection and (
                selection[0] <= 0
                or selection[-1] > 2**63 - 1
                or set(selection).difference(option.id for option in await uow.settings.baseline_options(selection))
            ):
                msg = "Choose an available baseline restriction."
                raise ValidationError(msg)
            await uow.settings.save_title_preference(actor.account_id, actor.discord_user_id, selection)
            await uow.commit()

    async def runtime_snapshot(self, *, for_edit: bool = False) -> tuple[RuntimeSettings, int]:
        """Read a settings revision for inspection or the result of an authorized edit."""
        await self._permissions.require(self._actor, SETTINGS_RUNTIME_EDIT if for_edit else SETTINGS_RUNTIME_VIEW)
        async with self._uow_factory() as uow:
            row = await uow.settings.runtime(self._runtime_defaults)
            result = RuntimeSettings.model_validate(row), row.revision
            await uow.commit()
            return result

    async def runtime_names(self, settings: RuntimeSettings) -> Mapping[int, str] | None:
        """Name the Discord IDs in `settings`, or return None when Discord is unavailable.

        An ID missing from the result is one Discord no longer knows, or the bot cannot see.
        """
        await self._permissions.require(self._actor, SETTINGS_RUNTIME_VIEW)
        return await self._discord.names(settings)

    async def owner_guild_channels(self) -> Sequence[DiscordChannel]:
        """List the channels runtime settings can pick from. Raises DiscordUnavailableError."""
        await self._permissions.require(self._actor, SETTINGS_RUNTIME_VIEW)
        return await self._discord.channels()

    async def owner_guild_roles(self) -> Sequence[DiscordRole]:
        """List the roles runtime settings can pick from. Raises DiscordUnavailableError."""
        await self._permissions.require(self._actor, SETTINGS_RUNTIME_VIEW)
        return await self._discord.roles()

    @property
    def owner_guild_id(self) -> int | None:
        return self._discord.owner_guild_id

    async def discord_guilds(self, guild_ids: Collection[int]) -> Mapping[int, DiscordGuild]:
        """Name guilds and their roles for permission administrators; unreadable guilds are left out."""
        await self._permissions.require(self._actor, PERM_SUBJECT_INSPECT)
        return await self._discord.guilds(guild_ids)

    async def guild_snapshot(self, guild_id: int) -> tuple[GuildSettings, int]:
        async with self._uow_factory() as uow:
            result = await guild_snapshot(uow, guild_id)
            await uow.commit()
            return result

    async def guild_joined(self, server_id: int) -> None:
        """Mark the bot as present, creating settings if this is its first visit."""
        async with self._uow_factory() as uow:
            settings = await uow.settings.get_or_create_for_update(server_id)
            settings.in_server = True
            await uow.commit()

    async def guild_removed(self, server_id: int) -> None:
        """Mark the bot as absent while retaining settings for a later rejoin."""
        async with self._uow_factory() as uow:
            settings = await uow.settings.get(server_id, for_update=True)
            if settings is not None:
                settings.in_server = False
                await uow.commit()

    async def sync_presence(self, present_server_ids: Iterable[int]) -> tuple[Sequence[int], Sequence[int]]:
        """Mark exactly the given guilds as present, creating settings for any not seen before.

        This repairs `guild_joined` and `guild_removed` events missed while the bot was offline.
        Pass every guild the bot is currently in: any guild not listed is marked absent.

        Returns:
            The guilds that became present and the guilds that became absent.
        """
        async with self._uow_factory() as uow:
            changes = await uow.settings.sync_presence(frozenset(present_server_ids))
            await uow.commit()
            return changes

    async def referenced_channels(self, server_id: int) -> frozenset[int]:
        """Return the channel IDs this guild's settings point at."""
        async with self._uow_factory() as uow:
            row = await uow.settings.get(server_id)
            if row is None:
                return frozenset()
            return frozenset(
                channel_id for column in CHANNEL_FIELDS.values() if (channel_id := getattr(row, column)) is not None
            )

    async def forget_channels(self, server_id: int, channel_ids: Collection[int]) -> tuple[Setting, ...]:
        """Clear every channel setting that points at one of the given deleted channels.

        Returns:
            The settings that were cleared.
        """
        async with self._uow_factory() as uow:
            row = await uow.settings.get(server_id, for_update=True)
            if row is None:
                return ()
            cleared: tuple[Setting, ...] = tuple(
                setting for setting, column in CHANNEL_FIELDS.items() if getattr(row, column) in channel_ids
            )
            for setting in cleared:
                setattr(row, CHANNEL_FIELDS[setting], None)
            await uow.commit()
            return cleared

    async def publication_settings(
        self, server_ids: Iterable[int], setting: Setting
    ) -> Mapping[int, tuple[int | None, str | None]]:
        """Read channel and locale overrides together for each known server."""
        async with self._uow_factory() as uow:
            rows = await uow.settings.get_many(server_ids)
            return {
                row.server_id: (cast(int | None, getattr(row, CHANNEL_FIELDS[setting])), row.locale) for row in rows
            }

    async def publication_channels(
        self, server_ids: Iterable[int], setting: Setting, *, existing: Mapping[int, int] = {}
    ) -> dict[int, tuple[int, str | None]]:
        """Map destination channels to guilds and locale overrides.

        Existing destinations keep their cards even if their guild no longer
        participates in new publications.
        """
        participating = set(server_ids)
        guilds = participating.union(existing.values())
        if not guilds:
            return {}
        configured = await self.publication_settings(guilds, setting)
        channels = {channel: (guild, configured.get(guild, (None, None))[1]) for channel, guild in existing.items()}
        for guild, (channel, locale) in configured.items():
            if guild in participating and channel is not None:
                channels[channel] = (guild, locale)
        return channels

    async def get(self, server_id: int, setting: Setting) -> int | None:
        """Return a channel ID, or None if the setting or server is missing."""
        async with self._uow_factory() as uow:
            row = await uow.settings.get(server_id)
            return None if row is None else cast(int | None, getattr(row, CHANNEL_FIELDS[setting]))

    async def get_all(self, server_id: int) -> SettingOptions:
        """Return every channel setting, or an empty mapping for an unknown server."""
        async with self._uow_factory() as uow:
            row = await uow.settings.get(server_id)
            if row is None:
                return {}
            return SettingOptions(**{setting: getattr(row, column) for setting, column in CHANNEL_FIELDS.items()})

    async def get_locale(self, server_id: int) -> str | None:
        """Get the server's admin-configured locale override, if any."""
        async with self._uow_factory() as uow:
            row = await uow.settings.get(server_id)
            return None if row is None else row.locale
