"""SQLAlchemy transactions that units of work build their repositories on."""

from collections.abc import AsyncGenerator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from functools import partial
from types import TracebackType
from typing import Generic, Literal, Self, TypeVar

import anyio
from anyio import CancelScope
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.core.actors import ActingContext
from squid.core.errors import DatabaseUnavailableError, InvalidStateError, ServiceUnavailableError
from squid.core.persistence.provenance import bind_work_attribution
from squid.core.unit_of_work import UnitOfWork, UnitOfWorkFactory


class SessionUnitOfWork:
    """Keep one application operation's repository writes in a single transaction.

    Subclasses build repositories on `_active_session`, so an operation can update a build and
    enqueue a notification, then commit both together. Persistence knows no feature's repositories;
    the application's subclass lives at the composition root.

    Enter once with `async with`, then explicitly call `commit()` to save changes.
    Exiting without a commit rolls back. Repositories can only be used while the
    unit of work is active; committing ends that access even if the commit fails.
    """

    def __init__(
        self, sessions: async_sessionmaker[AsyncSession], context: ActingContext, *, read_only: bool = False
    ) -> None:
        self._read_only = read_only
        self._sessions = sessions
        self._context = context
        self._impersonation_use = context.effective.audit_reference
        self._session: AsyncSession | None = None
        self._state: Literal["new", "active", "finished"] = "new"

    @property
    def context(self) -> ActingContext:
        return self._context

    def _active_session(self) -> AsyncSession:
        if self._state != "active" or self._session is None:
            message = "The unit of work is not active."
            raise InvalidStateError(message)
        return self._session

    async def __aenter__(self) -> Self:
        if self._state != "new":
            message = "A unit of work can only be entered once."
            raise InvalidStateError(message)
        self._session = self._sessions(expire_on_commit=False)
        try:
            await self._session.begin()
            # Check out the connection up front, so an exhausted pool or unreachable database is
            # reported as such rather than as whichever query happened to run first. Checkout sends
            # no statement, so callers can still choose the transaction's isolation level.
            if self._read_only:
                # asyncpg includes READ ONLY in BEGIN and resets the option on pool return.
                await self._session.connection(execution_options={"postgresql_readonly": True})
            else:
                await self._session.connection()
        except (PoolTimeoutError, DBAPIError, OSError) as error:
            await self._close()
            raise DatabaseUnavailableError from error
        except BaseException:
            await self._close()
            raise
        try:
            if not self._read_only:
                await bind_work_attribution(self._session, self._context)
        except BaseException:
            await self._close()
            raise
        self._state = "active"
        return self

    async def commit(self) -> None:
        """Commit the transaction and stop accepting repository operations."""
        session = self._active_session()
        try:
            if self._read_only:
                msg = "A read-only unit of work cannot commit."
                raise InvalidStateError(msg)
            await self._before_commit()
            await session.commit()
        finally:
            self._state = "finished"

    async def _before_commit(self) -> None:
        """Write anything that must commit with every transaction, while repositories still work."""

    async def __aexit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, traceback: TracebackType | None
    ) -> None:
        await self._close()

    async def _close(self) -> None:
        self._state = "finished"
        if self._session is not None:
            # Close rolls back unfinished work, including when the caller was cancelled.
            with CancelScope(shield=True):
                await self._session.close()
            self._session = None


SnapshotUow = TypeVar("SnapshotUow", bound=UnitOfWork, covariant=True)


@dataclass(frozen=True, slots=True)
class ExportSnapshot(Generic[SnapshotUow]):  # noqa: UP046 - preserve covariance through the factory
    """One read-only PostgreSQL snapshot that every query of a download reads from.

    Query the session directly, or reuse application readers through `uow_factory`, whose
    units of work run in savepoints of the same snapshot.
    """

    session: AsyncSession
    uow_factory: UnitOfWorkFactory[SnapshotUow]


type UnitOfWorkBuilder[UowT: UnitOfWork] = Callable[[async_sessionmaker[AsyncSession], ActingContext], UowT]
"""Build a unit of work on the given sessions, acting for the given context."""

type ExportSnapshots[UowT: UnitOfWork] = Callable[[], AbstractAsyncContextManager[ExportSnapshot[UowT]]]


@asynccontextmanager
async def export_snapshot[UowT: UnitOfWork](
    sessions: async_sessionmaker[AsyncSession], unit_of_work: UnitOfWorkBuilder[UowT], context: ActingContext
) -> AsyncGenerator[ExportSnapshot[UowT]]:
    """Open a snapshot for one download by `context`; generation is limited to 30 seconds."""
    try:
        with anyio.fail_after(30):
            async with sessions.begin() as session:
                await session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
                await session.execute(text("SET LOCAL TIME ZONE 'UTC'"))
                nested = async_sessionmaker(await session.connection(), join_transaction_mode="create_savepoint")
                yield ExportSnapshot(session, partial(unit_of_work, nested, context))
    except TimeoutError as exc:
        msg = "Export exceeded the generation time limit."
        raise ServiceUnavailableError(msg) from exc
