"""Helpers for observing real database operations in integration tests."""

from collections.abc import Callable, Collection, Generator, Mapping
from contextlib import contextmanager
from functools import partial

from sqlalchemy import event, inspect
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.actors import ActingContext, Actor
from squid.core.edits.application import EditExecutor, EditHandler
from squid.core.persistence.base import Base

TEST_WORKER = ActingContext.worker("test")
"""The acting context of units of work a test opens directly rather than through a service."""


def edit_executor(
    factory: Callable[[], SqlAlchemyUnitOfWork], handlers: Mapping[str, EditHandler[SqlAlchemyUnitOfWork]]
) -> Callable[..., EditExecutor[SqlAlchemyUnitOfWork]]:
    """Return an opener of executors whose units of work act for the `actor` it is called with."""

    def open_for(*, actor: Actor) -> EditExecutor[SqlAlchemyUnitOfWork]:
        return EditExecutor(acting_as(factory, ActingContext.direct(actor)), handlers)

    return open_for


def acting_as(factory: Callable[[], SqlAlchemyUnitOfWork], context: ActingContext) -> partial[SqlAlchemyUnitOfWork]:
    """Return `factory`, a `partial` of `SqlAlchemyUnitOfWork`, opening its units of work for `context` instead."""
    assert isinstance(factory, partial)
    sessions, _ = factory.args
    return partial(SqlAlchemyUnitOfWork, sessions, context, **factory.keywords)


def assert_loaded_detached(entity: Base, *, attributes: Collection[str] | None = None) -> None:
    """Assert that the selected attributes can be read after detachment.

    Defaults to scalar columns that load with the entity; relationships must be named explicitly.
    """
    state = inspect(entity)
    assert state.detached
    columns = {key for key, prop in state.mapper.column_attrs.items() if not prop.deferred}
    required = columns if attributes is None else set(attributes)
    for key in required:
        getattr(entity, key)


@contextmanager
def record_queries(sessions: async_sessionmaker[AsyncSession]) -> Generator[list[str]]:
    """Collect statements reaching before_cursor_execute on the factory's bound engine.

    The listener also sees other sessions using that engine. Statements that fail during
    execution are included; failures before the cursor event are not. The work attribution
    each transaction sets is left out, since it is bookkeeping rather than a query.
    """
    statements: list[str] = []
    engine = sessions.kw["bind"].sync_engine

    def before_cursor_execute(
        connection: Connection,
        cursor: object,
        statement: str,
        parameters: object,
        context: object,
        executemany: bool,
    ) -> None:
        if not statement.startswith("SET LOCAL squid.work_attribution"):
            statements.append(statement)

    event.listen(engine, "before_cursor_execute", before_cursor_execute)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", before_cursor_execute)
