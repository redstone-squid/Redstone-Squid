"""Types for the optional PostgreSQL backend."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from asyncpg import Connection, Pool, Record
else:
    try:
        from asyncpg import Connection, Pool, Record
    except ModuleNotFoundError:
        Connection = Pool = Record = object


__all__ = ["Connection", "Pool", "Record"]
