"""File-backed SQLite session and scoped stores."""

import asyncio
import sqlite3
import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Hashable
from contextlib import closing
from datetime import timedelta
from os import PathLike
from pathlib import Path
from typing import override

import anyio

from squid_storage.backends._sql import (
    SCOPED_SCHEMA_VERSION,
    SCOPED_TABLE,
    SESSION_SCHEMA_VERSION,
    SESSION_TABLE,
    _check_schema_version,
    _encode_scope,
    _validate_table_name,
)
from squid_storage.scoped import Slot, SlotVersionError
from squid_storage.sessions import (
    AdmissionToken,
    ClaimToken,
    SessionRecord,
    _validate_key,
    _validate_lease_seconds,
    _validate_owner,
    _validate_scope,
    _validate_victims,
)


class _SQLiteStore(ABC):
    """Wait for SQLite mutations to finish before AnyIO scope cancellation can release their callers."""

    def __init__(self, path: str | PathLike[str], table_name: str, clock: Callable[[], float]) -> None:
        self.path = Path(path)
        if self.path == Path(":memory:"):
            msg = "SQLite stores need a file shared by connections. Use MemoryScopedStore or MemorySessionStore instead"
            raise ValueError(msg)
        self.table_name = _validate_table_name(table_name)
        self._metadata_table = f"{self.table_name}_metadata"
        self._clock = clock
        self._initialized = False
        self._initialize_lock = asyncio.Lock()

    async def _initialize(self) -> None:
        if self._initialized:
            return
        async with self._initialize_lock:
            if not self._initialized:
                await anyio.to_thread.run_sync(self._open)
                self._initialized = True

    def _connection(self) -> closing[sqlite3.Connection]:
        return closing(sqlite3.connect(self.path, timeout=30))

    def _open(self) -> None:
        with self._connection() as connection, connection:
            # WAL persists in the file. Concurrent first opens can get SQLITE_BUSY
            # immediately when SQLite tries to upgrade the journal mode.
            deadline = time.monotonic() + 30
            while True:
                try:
                    connection.execute("PRAGMA journal_mode = WAL").close()
                    break
                except sqlite3.OperationalError as error:
                    if error.sqlite_errorcode != sqlite3.SQLITE_BUSY or time.monotonic() >= deadline:
                        raise
                    time.sleep(0.01)
            connection.execute("BEGIN IMMEDIATE")
            self._create_schema(connection)

    @abstractmethod
    def _create_schema(self, connection: sqlite3.Connection) -> None: ...


class SQLiteSessionStore(_SQLiteStore):
    """Persist fenced durable sessions in a SQLite file.

    SQLite is a single-host/shared-filesystem option. Lease expiry uses the
    supplied process wall clock, so every process accessing one file must share
    a sufficiently synchronized clock.

    Args:
        path: Database file path. Parent directories must already exist.
        table_name: Unqualified database table name. Derived helper tables use
            the same prefix.
        clock: Wall clock used for lease and reservation expiry.
    """

    def __init__(
        self,
        path: str | PathLike[str],
        *,
        table_name: str = SESSION_TABLE,
        clock: Callable[[], float] = time.time,
    ) -> None:
        super().__init__(path, table_name, clock)
        self._admissions_table = f"{self.table_name}_admissions"

    async def list(self) -> tuple[SessionRecord, ...]:
        await self._initialize()
        return await asyncio.to_thread(self._list_records)

    async def load(self, key: str) -> SessionRecord | None:
        _validate_key(key)
        await self._initialize()
        return await asyncio.to_thread(self._load, key)

    async def claim(self, key: str, owner: str, lease_seconds: float) -> ClaimToken | None:
        _validate_key(key)
        _validate_owner(owner)
        _validate_lease_seconds(lease_seconds)
        await self._initialize()
        return await anyio.to_thread.run_sync(self._claim, key, owner, lease_seconds)

    async def renew(self, token: ClaimToken, lease_seconds: float) -> bool:
        _validate_lease_seconds(lease_seconds)
        await self._initialize()
        return await anyio.to_thread.run_sync(self._renew, token, lease_seconds)

    async def save(self, token: ClaimToken, snapshot_payload: str, record_payload: str) -> bool:
        await self._initialize()
        return await anyio.to_thread.run_sync(self._save, token, snapshot_payload, record_payload)

    async def delete(self, token: ClaimToken) -> bool:
        await self._initialize()
        return await anyio.to_thread.run_sync(self._delete, token)

    async def release(self, token: ClaimToken) -> bool:
        await self._initialize()
        return await anyio.to_thread.run_sync(self._release, token)

    async def reserve(self, scope: str, owner: str, lease_seconds: float) -> AdmissionToken | None:
        _validate_scope(scope)
        _validate_owner(owner)
        _validate_lease_seconds(lease_seconds)
        await self._initialize()
        return await anyio.to_thread.run_sync(self._reserve, scope, owner, lease_seconds)

    async def inspect(self, reservation: AdmissionToken) -> tuple[SessionRecord, ...] | None:
        await self._initialize()
        return await asyncio.to_thread(self._inspect, reservation)

    async def commit(
        self,
        reservation: AdmissionToken,
        *,
        key: str,
        snapshot_payload: str,
        record_payload: str,
        victims: tuple[str, ...],
        lease_seconds: float,
    ) -> ClaimToken | None:
        _validate_key(key)
        _validate_victims(victims)
        _validate_lease_seconds(lease_seconds)
        await self._initialize()
        return await anyio.to_thread.run_sync(
            self._commit, reservation, key, snapshot_payload, record_payload, victims, lease_seconds
        )

    async def abandon(self, reservation: AdmissionToken) -> bool:
        await self._initialize()
        return await anyio.to_thread.run_sync(self._abandon, reservation)

    @override
    def _create_schema(self, connection: sqlite3.Connection) -> None:
        connection.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {self.table_name} (
                key TEXT PRIMARY KEY,
                scope TEXT NOT NULL,
                snapshot_payload TEXT NOT NULL,
                record_payload TEXT NOT NULL,
                claim_owner TEXT,
                claim_fence INTEGER,
                lease_until REAL,
                CHECK (
                    (claim_owner IS NULL AND claim_fence IS NULL AND lease_until IS NULL)
                    OR (claim_owner IS NOT NULL AND claim_fence IS NOT NULL AND lease_until IS NOT NULL)
                )
            )
            """
        )
        connection.execute(f"CREATE INDEX IF NOT EXISTS {self.table_name}_scope_idx ON {self.table_name} (scope, key)")
        connection.execute(
            f"CREATE TABLE IF NOT EXISTS {self._metadata_table} (name TEXT PRIMARY KEY, value INTEGER NOT NULL)"
        )
        connection.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {self._admissions_table} (
                scope TEXT PRIMARY KEY,
                owner TEXT NOT NULL,
                fence INTEGER NOT NULL,
                lease_until REAL NOT NULL
            )
            """
        )
        row = connection.execute(f"SELECT value FROM {self._metadata_table} WHERE name = 'schema_version'").fetchone()
        if row is None:
            connection.execute(
                f"INSERT INTO {self._metadata_table} (name, value) VALUES ('schema_version', ?)",
                (SESSION_SCHEMA_VERSION,),
            )
        else:
            _check_schema_version(str(row[0]), SESSION_SCHEMA_VERSION, self.table_name)
        maximum_fence = connection.execute(f"SELECT COALESCE(MAX(claim_fence), 0) FROM {self.table_name}").fetchone()[0]
        connection.execute(
            f"""
            INSERT INTO {self._metadata_table} (name, value) VALUES ('next_fence', ?)
            ON CONFLICT(name) DO UPDATE SET value = MAX(value, excluded.value)
            """,
            (maximum_fence,),
        )

    def _list_records(self) -> tuple[SessionRecord, ...]:
        with self._connection() as connection:
            rows = connection.execute(
                f"SELECT key, scope, snapshot_payload, record_payload FROM {self.table_name} ORDER BY key"
            ).fetchall()
        return tuple(SessionRecord(*(str(value) for value in row)) for row in rows)

    def _load(self, key: str) -> SessionRecord | None:
        with self._connection() as connection:
            row = connection.execute(
                f"SELECT key, scope, snapshot_payload, record_payload FROM {self.table_name} WHERE key = ?",
                (key,),
            ).fetchone()
        return None if row is None else SessionRecord(*(str(value) for value in row))

    def _claim(self, key: str, owner: str, lease_seconds: float) -> ClaimToken | None:
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            now = self._clock()
            row = connection.execute(
                f"SELECT claim_owner, lease_until FROM {self.table_name} WHERE key = ?", (key,)
            ).fetchone()
            if row is None or (row[0] != owner and row[1] is not None and float(row[1]) > now):
                connection.rollback()
                return None
            fence = self._mint_fence(connection)
            connection.execute(
                f"UPDATE {self.table_name} SET claim_owner = ?, claim_fence = ?, lease_until = ? WHERE key = ?",
                (owner, fence, now + lease_seconds, key),
            )
            connection.commit()
        return ClaimToken(key, owner, fence)

    def _renew(self, token: ClaimToken, lease_seconds: float) -> bool:
        with self._connection() as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            now = self._clock()
            cursor = connection.execute(
                f"""
                UPDATE {self.table_name} SET lease_until = ?
                WHERE key = ? AND claim_owner = ? AND claim_fence = ? AND lease_until > ?
                """,
                (now + lease_seconds, token.key, token.owner, token._fence, now),
            )
        return cursor.rowcount == 1

    def _save(self, token: ClaimToken, snapshot_payload: str, record_payload: str) -> bool:
        with self._connection() as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                f"""
                UPDATE {self.table_name} SET snapshot_payload = ?, record_payload = ?
                WHERE key = ? AND claim_owner = ? AND claim_fence = ? AND lease_until > ?
                """,
                (snapshot_payload, record_payload, token.key, token.owner, token._fence, self._clock()),
            )
        return cursor.rowcount == 1

    def _delete(self, token: ClaimToken) -> bool:
        with self._connection() as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                f"""
                DELETE FROM {self.table_name}
                WHERE key = ? AND claim_owner = ? AND claim_fence = ? AND lease_until > ?
                """,
                (token.key, token.owner, token._fence, self._clock()),
            )
        return cursor.rowcount == 1

    def _release(self, token: ClaimToken) -> bool:
        with self._connection() as connection, connection:
            cursor = connection.execute(
                f"""
                UPDATE {self.table_name} SET claim_owner = NULL, claim_fence = NULL, lease_until = NULL
                WHERE key = ? AND claim_owner = ? AND claim_fence = ?
                """,
                (token.key, token.owner, token._fence),
            )
        return cursor.rowcount == 1

    def _reserve(self, scope: str, owner: str, lease_seconds: float) -> AdmissionToken | None:
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            now = self._clock()
            current = connection.execute(
                f"SELECT owner, lease_until FROM {self._admissions_table} WHERE scope = ?", (scope,)
            ).fetchone()
            if current is not None and current[0] != owner and float(current[1]) > now:
                connection.rollback()
                return None
            fence = self._mint_fence(connection)
            connection.execute(
                f"""
                INSERT INTO {self._admissions_table} (scope, owner, fence, lease_until)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(scope) DO UPDATE SET
                    owner = excluded.owner, fence = excluded.fence, lease_until = excluded.lease_until
                """,
                (scope, owner, fence, now + lease_seconds),
            )
            connection.commit()
        return AdmissionToken(scope, owner, fence)

    def _inspect(self, reservation: AdmissionToken) -> tuple[SessionRecord, ...] | None:
        with self._connection() as connection:
            # A concurrent admission must not replace the records between these reads.
            connection.execute("BEGIN")
            valid = connection.execute(
                f"""
                SELECT TRUE FROM {self._admissions_table}
                WHERE scope = ? AND owner = ? AND fence = ? AND lease_until > ?
                """,
                (reservation.scope, reservation.owner, reservation._fence, self._clock()),
            ).fetchone()
            if valid is None:
                return None
            rows = connection.execute(
                f"SELECT key, scope, snapshot_payload, record_payload FROM {self.table_name} WHERE scope = ? ORDER BY key",
                (reservation.scope,),
            ).fetchall()
        return tuple(SessionRecord(*(str(value) for value in row)) for row in rows)

    def _commit(
        self,
        reservation: AdmissionToken,
        key: str,
        snapshot_payload: str,
        record_payload: str,
        victims: tuple[str, ...],
        lease_seconds: float,
    ) -> ClaimToken | None:
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            now = self._clock()
            valid = connection.execute(
                f"""
                SELECT TRUE FROM {self._admissions_table}
                WHERE scope = ? AND owner = ? AND fence = ? AND lease_until > ?
                """,
                (reservation.scope, reservation.owner, reservation._fence, now),
            ).fetchone()
            if valid is None or not self._retirement_is_valid(connection, reservation.scope, key, victims):
                connection.rollback()
                return None
            if victims:
                placeholders = ", ".join("?" for _ in victims)
                connection.execute(
                    f"DELETE FROM {self.table_name} WHERE scope = ? AND key IN ({placeholders})",
                    (reservation.scope, *victims),
                )
            fence = self._mint_fence(connection)
            connection.execute(
                f"""
                INSERT INTO {self.table_name}
                    (key, scope, snapshot_payload, record_payload, claim_owner, claim_fence, lease_until)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    key,
                    reservation.scope,
                    snapshot_payload,
                    record_payload,
                    reservation.owner,
                    fence,
                    now + lease_seconds,
                ),
            )
            connection.execute(
                f"DELETE FROM {self._admissions_table} WHERE scope = ? AND owner = ? AND fence = ?",
                (reservation.scope, reservation.owner, reservation._fence),
            )
            connection.commit()
        return ClaimToken(key, reservation.owner, fence)

    def _retirement_is_valid(
        self, connection: sqlite3.Connection, scope: str, key: str, victims: tuple[str, ...]
    ) -> bool:
        victim_keys = set(victims)
        existing = connection.execute(f"SELECT scope FROM {self.table_name} WHERE key = ?", (key,)).fetchone()
        if existing is not None and key not in victim_keys:
            return False
        if not victims:
            return True
        placeholders = ", ".join("?" for _ in victims)
        wrong_scope = connection.execute(
            f"SELECT TRUE FROM {self.table_name} WHERE key IN ({placeholders}) AND scope <> ? LIMIT 1",
            (*victims, scope),
        ).fetchone()
        return wrong_scope is None

    def _abandon(self, reservation: AdmissionToken) -> bool:
        with self._connection() as connection, connection:
            cursor = connection.execute(
                f"DELETE FROM {self._admissions_table} WHERE scope = ? AND owner = ? AND fence = ?",
                (reservation.scope, reservation.owner, reservation._fence),
            )
        return cursor.rowcount == 1

    def _mint_fence(self, connection: sqlite3.Connection) -> int:
        row = connection.execute(
            f"UPDATE {self._metadata_table} SET value = value + 1 WHERE name = 'next_fence' RETURNING value"
        ).fetchone()
        if row is None:
            message = "session store fence counter is missing"
            raise RuntimeError(message)
        return int(row[0])


class SQLiteScopedStore(_SQLiteStore):
    """Persist scoped values in SQLite using sqlite3 outside the event loop.

    Operations open their own connections and create the schema lazily. Hosts sharing
    one file need synchronized wall clocks for expiry. Use one scope type per slot
    (str, bytes, int, bool or a finite float excluding negative zero), or supply
    a stable scope_encoder that maps equal scopes to the same key and distinct
    scopes to different keys.
    """

    def __init__(
        self,
        path: str | PathLike[str],
        *,
        table_name: str = SCOPED_TABLE,
        clock: Callable[[], float] = time.time,
        scope_encoder: Callable[[Hashable], str] | None = None,
    ) -> None:
        super().__init__(path, table_name, clock)
        self._scope_encoder = scope_encoder

    async def get[S: Hashable, V](self, slot: Slot[S, V], scope: S, *, touch: bool = False) -> V | None:
        scope_key = _encode_scope(scope, self._scope_encoder)
        await self._initialize()
        stored = await anyio.to_thread.run_sync(self._get, slot, scope_key, touch, abandon_on_cancel=not touch)
        return None if stored is None else slot.decode(*stored)

    async def put[S: Hashable, V](
        self,
        slot: Slot[S, V],
        scope: S,
        value: V,
        *,
        ttl: timedelta | None = None,
    ) -> None:
        scope_key = _encode_scope(scope, self._scope_encoder)
        if slot.version >= 2**63:
            msg = f"slot {slot.name!r} version exceeds the SQLite limit of {2**63 - 1}"
            raise SlotVersionError(msg)
        payload = slot.encode(value)
        ttl_seconds = slot.ttl_seconds(ttl)
        await self._initialize()
        await anyio.to_thread.run_sync(self._put, slot, scope_key, payload, ttl_seconds)

    async def delete[S: Hashable, V](self, slot: Slot[S, V], scope: S) -> bool:
        scope_key = _encode_scope(scope, self._scope_encoder)
        await self._initialize()
        return await anyio.to_thread.run_sync(self._drop, slot.name, scope_key)

    async def purge(self) -> int:
        await self._initialize()
        return await anyio.to_thread.run_sync(self._purge_expired)

    @override
    def _create_schema(self, connection: sqlite3.Connection) -> None:
        connection.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {self.table_name} (
                slot_name TEXT NOT NULL,
                scope_key TEXT NOT NULL,
                payload TEXT NOT NULL,
                version INTEGER NOT NULL,
                ttl_seconds REAL,
                expires_at REAL,
                PRIMARY KEY (slot_name, scope_key),
                CHECK (version > 0),
                CHECK (ttl_seconds IS NULL OR ttl_seconds > 0),
                CHECK ((ttl_seconds IS NULL AND expires_at IS NULL) OR
                      (ttl_seconds IS NOT NULL AND expires_at IS NOT NULL))
            )
            """
        )
        connection.execute(
            f"CREATE TABLE IF NOT EXISTS {self._metadata_table} (name TEXT PRIMARY KEY, value INTEGER NOT NULL)"
        )
        row = connection.execute(f"SELECT value FROM {self._metadata_table} WHERE name = 'schema_version'").fetchone()
        if row is None:
            connection.execute(
                f"INSERT INTO {self._metadata_table} (name, value) VALUES ('schema_version', ?)",
                (SCOPED_SCHEMA_VERSION,),
            )
        else:
            _check_schema_version(str(row[0]), SCOPED_SCHEMA_VERSION, self.table_name)

    def _get[S: Hashable, V](self, slot: Slot[S, V], scope_key: str, touch: bool) -> tuple[str, int] | None:
        with self._connection() as connection:
            if touch:
                connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                f"""
                SELECT payload, version, ttl_seconds
                FROM {self.table_name}
                WHERE slot_name = ? AND scope_key = ?
                  AND (expires_at IS NULL OR expires_at > ?)
                """,
                (slot.name, scope_key, self._clock()),
            ).fetchone()
            if row is None:
                return None
            if touch and row[2] is not None:
                slot.check_version(row[1])
                expires_at = self._clock() + float(row[2])
                connection.execute(
                    f"UPDATE {self.table_name} SET expires_at = ? WHERE slot_name = ? AND scope_key = ?",
                    (expires_at, slot.name, scope_key),
                )
                connection.commit()
        return str(row[0]), row[1]

    def _put[S: Hashable, V](self, slot: Slot[S, V], scope_key: str, payload: str, ttl_seconds: float | None) -> None:
        with self._connection() as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            now = self._clock()
            # SQLite's INTEGER affinity also allows fractional and text versions.
            # Check live rows under the writer lock with the same rules as reads.
            row = connection.execute(
                f"""
                SELECT version FROM {self.table_name}
                WHERE slot_name = ? AND scope_key = ?
                  AND (expires_at IS NULL OR expires_at > ?)
                """,
                (slot.name, scope_key, now),
            ).fetchone()
            if row is not None:
                slot.check_version(row[0])
            expires_at = None if ttl_seconds is None else now + ttl_seconds
            connection.execute(
                f"""
                INSERT INTO {self.table_name}
                    (slot_name, scope_key, payload, version, ttl_seconds, expires_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(slot_name, scope_key) DO UPDATE SET
                    payload = excluded.payload,
                    version = excluded.version,
                    ttl_seconds = excluded.ttl_seconds,
                    expires_at = excluded.expires_at
                """,
                (slot.name, scope_key, payload, slot.version, ttl_seconds, expires_at),
            )

    def _drop(self, slot_name: str, scope_key: str) -> bool:
        with self._connection() as connection, connection:
            cursor = connection.execute(
                f"DELETE FROM {self.table_name} WHERE slot_name = ? AND scope_key = ?",
                (slot_name, scope_key),
            )
        return cursor.rowcount == 1

    def _purge_expired(self) -> int:
        with self._connection() as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                f"DELETE FROM {self.table_name} WHERE expires_at IS NOT NULL AND expires_at <= ?",
                (self._clock(),),
            )
        return cursor.rowcount
