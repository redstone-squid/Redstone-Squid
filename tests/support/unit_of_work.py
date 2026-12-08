"""Common scope behavior for service test doubles."""

from collections.abc import Awaitable, Callable, Sequence
from contextlib import nullcontext
from copy import deepcopy
from dataclasses import dataclass, field, fields, is_dataclass
from types import TracebackType
from typing import Self, override

from squid.core.actors import ActingContext
from squid.core.builds.application.queries import ListedBuild
from squid.core.builds.history import BuildEditActor, HistoryOperation
from squid.core.unit_of_work import EventFact, UnitOfWork, UnitOfWorkFactory
from tests.support.database import TEST_WORKER


@dataclass
class CommittedState[StateT]:
    """State and copy policy shared by successive fake transactions.

    The default deep copy isolates nested mutations. A shallow or identity copier shares
    nested objects, so tests using one must not assume full rollback isolation.
    """

    value: StateT
    clone: Callable[[StateT], StateT] = deepcopy
    """Copy values for a transaction or commit; mapped entities can supply their own copier."""

    events: list[EventFact] = field(default_factory=list)


class FakeBuildEditing:
    """Attribution scope for service tests; database tests exercise recording itself."""

    def editing(
        self,
        *,
        actor: BuildEditActor,
        source: str,
        operation: HistoryOperation = "edit",
        comment: str | None = None,
        correlation_kind: str | None = None,
        correlation_id: str | None = None,
    ) -> nullcontext[None]:
        return nullcontext()

    async def get_summaries(self, build_ids: Sequence[int]) -> Sequence[ListedBuild]:
        return ()


class FakeUnitOfWork[StateT]:
    """Give a service a working copy of state and publish its changes when it commits.

    The copy policy comes from CommittedState and defaults to a deep copy.
    Exiting does not commit or restore the working copy. Uncommitted work is discarded only
    by dropping the scope, and committed changes survive a later exception. This fake does
    not model locking, concurrent writers, or a database transaction's closed-state checks.
    """

    def __init__(self, committed: CommittedState[StateT], *, context: ActingContext = TEST_WORKER) -> None:
        self._pending_events: list[EventFact] = []
        self._committed = committed
        self.context = context
        self.state = committed.clone(committed.value)

    @property
    def builds(self) -> FakeBuildEditing:
        return FakeBuildEditing()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, traceback: TracebackType | None
    ) -> None:
        pass

    async def emit(self, event: EventFact) -> None:
        self._pending_events.append(event)

    async def commit(self) -> None:
        self._committed.events.extend(self._pending_events)
        self._pending_events.clear()
        self._committed.value = self._committed.clone(self.state)


async def transact[UowT: UnitOfWork, ResultT](
    factory: UnitOfWorkFactory[UowT], operation: Callable[[UowT], Awaitable[ResultT]], *, commit: bool = False
) -> ResultT:
    """Run a repository operation in an explicit read or write transaction."""
    async with factory() as uow:
        result = await operation(uow)
        if commit:
            await uow.commit()
        return result


class PublishingFakeUnitOfWork[StateT](FakeUnitOfWork[StateT]):
    """Copy committed attributes into the original fixture object so assertions see them.

    Support dataclass instances or objects with __dict__. Attributes are assigned or updated;
    keys deleted from a regular object's working copy are not removed from the fixture.
    """

    def __init__(
        self, state: StateT, *, clone: Callable[[StateT], StateT] = deepcopy, context: ActingContext = TEST_WORKER
    ) -> None:
        self._published = state
        super().__init__(CommittedState(state, clone=clone), context=context)

    @override
    async def commit(self) -> None:
        await super().commit()
        snapshot = self._committed.value
        if is_dataclass(snapshot) and not isinstance(snapshot, type):
            for field in fields(snapshot):
                setattr(self._published, field.name, getattr(snapshot, field.name))
        else:
            vars(self._published).update(vars(snapshot))
