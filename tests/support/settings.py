"""Settings test doubles that capture entity state when the service commits."""

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import replace
from typing import override

from squid.core.cache import TtlCache
from squid.core.catalogue.domain.baseline import BaselinePreferences, BaselineRestriction, TitleBaseline
from squid.core.settings.application import SettingsService
from squid.core.settings.domain.runtime import RuntimeSettings
from squid.core.settings.models import RuntimeSetting, ServerSetting
from squid.core.voting.application.ports import VoteRepository
from tests.support.unit_of_work import CommittedState, FakeUnitOfWork


class FakeSettingsRepository:
    def __init__(self, rows: dict[int, ServerSetting]) -> None:
        self.rows = rows

    async def baseline_options(self, ids: Collection[int] | None = None) -> tuple[BaselineRestriction, ...]:
        return ()

    async def discord_locale(self, discord_id: int) -> str | None:
        return None

    async def save_discord_locale(self, discord_id: int, locale: str | None) -> None:
        raise NotImplementedError

    async def time_zone(self, account_id: int) -> str | None:
        return None

    async def save_time_zone(self, account_id: int, zone: str | None) -> None:
        raise NotImplementedError

    async def title_preference(self, account: int | None, discord: int | None) -> tuple[int, ...] | None:
        return None

    async def save_title_preference(
        self, account: int | None, discord: int | None, value: tuple[int, ...] | None
    ) -> None:
        raise NotImplementedError

    async def runtime(self, defaults: RuntimeSettings, *, for_update: bool = False) -> RuntimeSetting:
        return RuntimeSetting(id=1, **defaults.model_dump())

    async def record_runtime_change(
        self, actor_account_id: int, before: RuntimeSettings, after: RuntimeSettings
    ) -> None:
        raise NotImplementedError

    async def get(self, server_id: int, *, for_update: bool = False) -> ServerSetting | None:
        return self.rows.get(server_id)

    async def get_many(self, server_ids: Iterable[int]) -> Sequence[ServerSetting]:
        return [self.rows[server_id] for server_id in dict.fromkeys(server_ids) if server_id in self.rows]

    async def get_or_create_for_update(self, server_id: int) -> ServerSetting:
        return self.rows.setdefault(server_id, ServerSetting(server_id=server_id))

    async def sync_presence(self, present_server_ids: Collection[int]) -> tuple[Sequence[int], Sequence[int]]:
        joined = [server_id for server_id in present_server_ids if server_id not in self.rows]
        left: list[int] = []
        for server_id in joined:
            self.rows[server_id] = ServerSetting(server_id=server_id)
        for row in self.rows.values():
            present = row.server_id in present_server_ids
            if row.in_server != present:
                (joined if present else left).append(row.server_id)
                row.in_server = present
        return sorted(joined), sorted(left)


def settings_state(rows: dict[int, ServerSetting] | None = None) -> CommittedState[dict[int, ServerSetting]]:
    return CommittedState(rows if rows is not None else {}, clone=_copy_settings)


def _copy_settings(rows: dict[int, ServerSetting]) -> dict[int, ServerSetting]:
    return {key: replace(row) for key, row in rows.items()}


class FakeSettingsUnitOfWork(FakeUnitOfWork[dict[int, ServerSetting]]):
    @property
    def votes(self) -> VoteRepository:
        raise NotImplementedError

    @property
    def settings(self) -> FakeSettingsRepository:
        return FakeSettingsRepository(self.state)


class RuntimeSettingsStub(SettingsService):
    """Mutable snapshot for testing consumers across runtime edits."""

    def __init__(self, value: RuntimeSettings | None = None) -> None:
        self._baselines = TtlCache(ttl_seconds=30)
        self.value = value or RuntimeSettings()

    @override
    async def personal_locale(self) -> str | None:
        return None

    @override
    async def baseline_preferences(self, *, shared: bool = False) -> BaselinePreferences:
        return BaselinePreferences((), None, self.value.title_baseline)

    @override
    async def effective_baseline(self, *, shared: bool = False) -> TitleBaseline | None:
        return (await self.baseline_preferences(shared=shared)).effective

    @override
    async def published_baseline(self) -> TitleBaseline | None:
        return await self.effective_baseline(shared=True)

    @override
    async def get_runtime(self) -> RuntimeSettings:
        return self.value

    @override
    async def runtime_snapshot(self, *, for_edit: bool = False) -> tuple[RuntimeSettings, int]:
        return self.value, 1

    @override
    async def runtime_names(self, settings: RuntimeSettings) -> Mapping[int, str] | None:
        return None
