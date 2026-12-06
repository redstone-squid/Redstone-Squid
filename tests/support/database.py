"""Helpers for observing real database operations in integration tests."""

from collections.abc import Collection, Iterator
from contextlib import contextmanager

from sqlalchemy import event, inspect
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.core.persistence.base import Base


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
def record_queries(sessions: async_sessionmaker[AsyncSession]) -> Iterator[list[str]]:
    """Collect statements reaching before_cursor_execute on the factory's bound engine.

    The listener also sees other sessions using that engine. Statements that fail during
    execution are included; failures before the cursor event are not.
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
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", before_cursor_execute)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", before_cursor_execute)
