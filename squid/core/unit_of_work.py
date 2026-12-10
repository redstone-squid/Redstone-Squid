"""Application-owned transactions and their bound repositories."""

from collections.abc import Callable
from types import TracebackType
from typing import ClassVar, Protocol, Self

from squid.core.actors import ActingContext


class EventFact(Protocol):
    """A business transition ready for transactional publication."""

    event_type: ClassVar[str]
    aggregate_kind: ClassVar[str]
    schema_version: ClassVar[int]

    @property
    def aggregate_id(self) -> int: ...

    def payload(self) -> dict[str, object]: ...


class ReadUnitOfWork(Protocol):
    """Read through repositories bound to one transaction."""

    async def __aenter__(self) -> Self: ...

    async def __aexit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, traceback: TracebackType | None
    ) -> None: ...


class UnitOfWork(ReadUnitOfWork, Protocol):
    """Group repository changes in a transaction that the caller must commit.

    Enter the scope with `async with` and use it from one task. Call `commit()`
    to save changes; leaving without committing rolls them back. After commit,
    the scope no longer accepts repository calls, even before the context exits.
    Loaded entities detach when the scope closes, so later edits are not saved.
    """

    async def emit(self, event: EventFact) -> None: ...

    async def commit(self) -> None: ...


class AttributedUnitOfWork(UnitOfWork, Protocol):
    """A unit of work that tells its user who is acting, operator and session included.

    Services read the full context here only for attribution: replay binding, impersonation and
    browser sessions. Authorization uses the actor the service was opened with.
    """

    @property
    def context(self) -> ActingContext: ...


type UnitOfWorkFactory[UowT: ReadUnitOfWork] = Callable[[], UowT]
