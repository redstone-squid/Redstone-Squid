"""Changes staged in a build editor, kept briefly so a closed editor can restore them."""

from collections.abc import Mapping
from typing import NamedTuple, Protocol

from whenever import Instant, TimeDelta

from squid.core.actors import Actor
from squid.core.errors import JSONValue
from squid.core.unit_of_work import UnitOfWork, UnitOfWorkFactory

RETENTION = TimeDelta(hours=7 * 24)


class StagedAnswer(NamedTuple):
    """An edit-form answer as the build had it, and as the editor changed it."""

    before: JSONValue
    after: JSONValue


type StagedAnswers = Mapping[str, StagedAnswer]
"""Changed answers by edit-form field ID."""


class StagedBuildEditRepository(Protocol):
    async def get(self, account_id: int, build_id: int, *, since: Instant) -> StagedAnswers: ...

    async def replace(self, account_id: int, build_id: int, answers: StagedAnswers, *, expired_before: Instant) -> None:
        """Store the answers, or remove the row if there are none, and delete rows saved before `expired_before`."""
        ...


class StagedBuildEditUnitOfWork(UnitOfWork, Protocol):
    @property
    def staged_build_edits(self) -> StagedBuildEditRepository: ...


class StagedBuildEdits:
    """An account's unsaved changes to each build.

    They grant nothing: the editor checks permission when it opens, and again when it saves.
    """

    def __init__(self, uow_factory: UnitOfWorkFactory[StagedBuildEditUnitOfWork], *, actor: Actor) -> None:
        self._uow_factory = uow_factory
        self._actor = actor

    async def get(self, build_id: int) -> StagedAnswers:
        async with self._uow_factory() as uow:
            return await uow.staged_build_edits.get(
                self._actor.require_account_id(), build_id, since=Instant.now() - RETENTION
            )

    async def save(self, build_id: int, answers: StagedAnswers) -> None:
        async with self._uow_factory() as uow:
            await uow.staged_build_edits.replace(
                self._actor.require_account_id(), build_id, answers, expired_before=Instant.now() - RETENTION
            )
            await uow.commit()
