"""Server settings application ports."""

from collections.abc import Collection, Iterable, Sequence
from typing import Protocol

from squid.core.catalogue.domain.baseline import BaselineRestriction
from squid.core.settings.domain.runtime import RuntimeSettings
from squid.core.settings.models import RuntimeSetting, ServerSetting
from squid.core.unit_of_work import UnitOfWork
from squid.core.voting.application.ports import VoteRepository


class SettingsRepository(Protocol):
    """Settings entities attached to the caller's transaction."""

    async def baseline_options(self, ids: Collection[int] | None = None) -> tuple[BaselineRestriction, ...]: ...

    async def discord_locale(self, discord_id: int) -> str | None: ...

    async def save_discord_locale(self, discord_id: int, locale: str | None) -> None: ...

    async def time_zone(self, account_id: int) -> str | None: ...

    async def save_time_zone(self, account_id: int, zone: str | None) -> None: ...

    async def title_preference(self, account: int | None, discord: int | None) -> tuple[int, ...] | None: ...

    async def save_title_preference(
        self, account: int | None, discord: int | None, value: tuple[int, ...] | None
    ) -> None: ...

    async def runtime(self, defaults: RuntimeSettings, *, for_update: bool = False) -> RuntimeSetting: ...

    async def record_runtime_change(
        self, actor_account_id: int, before: RuntimeSettings, after: RuntimeSettings
    ) -> None: ...

    async def get(self, server_id: int, *, for_update: bool = False) -> ServerSetting | None: ...

    async def get_many(self, server_ids: Iterable[int]) -> Sequence[ServerSetting]: ...

    async def get_or_create_for_update(self, server_id: int) -> ServerSetting: ...

    async def sync_presence(self, present_server_ids: Collection[int]) -> tuple[Sequence[int], Sequence[int]]: ...


class SettingsUnitOfWork(UnitOfWork, Protocol):
    """Transaction and repositories used by SettingsService."""

    @property
    def settings(self) -> SettingsRepository: ...


class GuildSettingsUnitOfWork(SettingsUnitOfWork, Protocol):
    @property
    def votes(self) -> VoteRepository: ...
