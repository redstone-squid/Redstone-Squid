"""PostgreSQL session and scoped stores."""

import asyncio
from abc import ABC, abstractmethod
from collections.abc import Callable, Hashable
from datetime import timedelta
from typing import cast, override

from squid_storage.backends._asyncpg import Connection, Pool, Record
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


class _PostgresStore(ABC):
    def __init__(self, pool: Pool, table_name: str, schema_version: int) -> None:
        self.pool = pool
        self.table_name = _validate_table_name(table_name)
        # SQL folds unquoted identifiers to lowercase. Every spelling of one
        # table must use the same schema and admission advisory locks.
        self._lock_namespace = self.table_name.lower()
        self._metadata_table = f"{self.table_name}_metadata"
        self._schema_version = schema_version
        self._initialized = False
        self._initialize_lock = asyncio.Lock()

    async def _initialize(self) -> None:
        if self._initialized:
            return
        async with self._initialize_lock:
            if self._initialized:
                return
            async with self.pool.acquire() as connection, connection.transaction():
                await connection.execute("SELECT pg_advisory_xact_lock(hashtext($1))", self._lock_namespace)
                # Pool proxies forward Connection methods dynamically.
                await self._create_schema(cast(Connection, connection))
                await connection.execute(
                    f"CREATE TABLE IF NOT EXISTS {self._metadata_table} (name TEXT PRIMARY KEY, value BIGINT NOT NULL)"
                )
                version = await connection.fetchval(
                    f"SELECT value FROM {self._metadata_table} WHERE name = 'schema_version'"
                )
                if version is None:
                    await connection.execute(
                        f"INSERT INTO {self._metadata_table} (name, value) VALUES ('schema_version', $1)",
                        self._schema_version,
                    )
                else:
                    _check_schema_version(str(version), self._schema_version, self.table_name)
            self._initialized = True

    @abstractmethod
    async def _create_schema(self, connection: Connection) -> None: ...


class PostgresSessionStore(_PostgresStore):
    """Persist fenced durable sessions through an asyncpg pool.

    PostgreSQL is the multi-host store. Every expiry comparison and every new
    deadline uses ``clock_timestamp()`` in the database; hosts supply lease
    durations, never absolute timestamps, so process clock skew cannot create
    overlapping owners. Claim and admission fences come from one PostgreSQL
    sequence and therefore increase monotonically across all callers.

    Args:
        pool: Caller-owned asyncpg connection pool; the store creates its tables lazily.
        table_name: Unqualified database table name. Derived helper objects use
            the same prefix.
    """

    def __init__(self, pool: Pool, *, table_name: str = SESSION_TABLE) -> None:
        super().__init__(pool, table_name, SESSION_SCHEMA_VERSION)
        self._admissions_table = f"{self.table_name}_admissions"
        self._fence_sequence = f"{self.table_name}_fence_seq"
        # An UPDATE can evaluate both its predicate and its new deadline
        # before waiting for a row lock. Read the clock only after locking.
        self._lock_session = f"""
            WITH locked AS MATERIALIZED (
                SELECT key, claim_owner, claim_fence, lease_until
                FROM {self.table_name} WHERE key = $1 FOR UPDATE
            )
        """
        self._live_claim = """
            SELECT key FROM locked
            WHERE claim_owner = $2 AND claim_fence = $3 AND lease_until > clock_timestamp()
        """

    async def list(self) -> tuple[SessionRecord, ...]:
        await self._initialize()
        rows = await self.pool.fetch(
            f"SELECT key, scope, snapshot_payload, record_payload FROM {self.table_name} ORDER BY key"
        )
        return tuple(_stored_record(row) for row in rows)

    async def load(self, key: str) -> SessionRecord | None:
        _validate_key(key)
        await self._initialize()
        row = await self.pool.fetchrow(
            f"SELECT key, scope, snapshot_payload, record_payload FROM {self.table_name} WHERE key = $1",
            key,
        )
        return None if row is None else _stored_record(row)

    async def claim(self, key: str, owner: str, lease_seconds: float) -> ClaimToken | None:
        _validate_key(key)
        _validate_owner(owner)
        _validate_lease_seconds(lease_seconds)
        await self._initialize()
        fence = await self.pool.fetchval(
            f"""
            {self._lock_session}
            UPDATE {self.table_name}
            SET claim_owner = $2,
                claim_fence = nextval('{self._fence_sequence}'),
                lease_until = clock_timestamp() + ($3::double precision * INTERVAL '1 second')
            WHERE key = (
                SELECT key FROM locked
                WHERE claim_owner = $2 OR lease_until IS NULL OR lease_until <= clock_timestamp()
            )
            RETURNING claim_fence
            """,
            key,
            owner,
            lease_seconds,
        )
        return None if fence is None else ClaimToken(key, owner, int(fence))

    async def renew(self, token: ClaimToken, lease_seconds: float) -> bool:
        _validate_lease_seconds(lease_seconds)
        await self._initialize()
        renewed = await self.pool.fetchval(
            f"""
            {self._lock_session}
            UPDATE {self.table_name}
            SET lease_until = clock_timestamp() + ($4::double precision * INTERVAL '1 second')
            WHERE key = ({self._live_claim})
            RETURNING TRUE
            """,
            token.key,
            token.owner,
            token._fence,
            lease_seconds,
        )
        return renewed is True

    async def save(self, token: ClaimToken, snapshot_payload: str, record_payload: str) -> bool:
        await self._initialize()
        saved = await self.pool.fetchval(
            f"""
            {self._lock_session}
            UPDATE {self.table_name} SET snapshot_payload = $4, record_payload = $5
            WHERE key = ({self._live_claim})
            RETURNING TRUE
            """,
            token.key,
            token.owner,
            token._fence,
            snapshot_payload,
            record_payload,
        )
        return saved is True

    async def delete(self, token: ClaimToken) -> bool:
        await self._initialize()
        deleted = await self.pool.fetchval(
            f"""
            {self._lock_session}
            DELETE FROM {self.table_name}
            WHERE key = ({self._live_claim})
            RETURNING TRUE
            """,
            token.key,
            token.owner,
            token._fence,
        )
        return deleted is True

    async def release(self, token: ClaimToken) -> bool:
        await self._initialize()
        released = await self.pool.fetchval(
            f"""
            UPDATE {self.table_name}
            SET claim_owner = NULL, claim_fence = NULL, lease_until = NULL
            WHERE key = $1 AND claim_owner = $2 AND claim_fence = $3
            RETURNING TRUE
            """,
            token.key,
            token.owner,
            token._fence,
        )
        return released is True

    async def reserve(self, scope: str, owner: str, lease_seconds: float) -> AdmissionToken | None:
        _validate_scope(scope)
        _validate_owner(owner)
        _validate_lease_seconds(lease_seconds)
        await self._initialize()
        # Even the insert path can wait on an uncommitted deletion. Lock or
        # create the row first, then grant the full lease under that lock.
        async with self.pool.acquire() as connection, connection.transaction():
            acquired = await connection.fetchval(
                f"""
                INSERT INTO {self._admissions_table} (scope, owner, fence, lease_until)
                VALUES ($1, $2, 0, '-infinity')
                ON CONFLICT(scope) DO UPDATE SET owner = excluded.owner
                WHERE {self._admissions_table}.owner = $2
                   OR {self._admissions_table}.lease_until <= clock_timestamp()
                RETURNING TRUE
                """,
                scope,
                owner,
            )
            if not acquired:
                return None
            fence = await connection.fetchval(
                f"""
                UPDATE {self._admissions_table}
                SET fence = nextval('{self._fence_sequence}'),
                    lease_until = clock_timestamp() + ($2::double precision * INTERVAL '1 second')
                WHERE scope = $1 RETURNING fence
                """,
                scope,
                lease_seconds,
            )
        return AdmissionToken(scope, owner, int(fence))

    async def inspect(self, reservation: AdmissionToken) -> tuple[SessionRecord, ...] | None:
        await self._initialize()
        # Read both the fence and its sessions from one snapshot.
        async with (
            self.pool.acquire() as connection,
            connection.transaction(isolation="repeatable_read", readonly=True),
        ):
            valid = await connection.fetchval(
                f"""
                SELECT TRUE FROM {self._admissions_table}
                WHERE scope = $1 AND owner = $2 AND fence = $3
                  AND lease_until > clock_timestamp()
                """,
                reservation.scope,
                reservation.owner,
                reservation._fence,
            )
            if valid is not True:
                return None
            rows = await connection.fetch(
                f"""
                SELECT key, scope, snapshot_payload, record_payload
                FROM {self.table_name} WHERE scope = $1 ORDER BY key
                """,
                reservation.scope,
            )
        return tuple(_stored_record(row) for row in rows)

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
        async with self.pool.acquire() as connection, connection.transaction():
            valid = await connection.fetchval(
                f"""
                SELECT TRUE FROM {self._admissions_table}
                WHERE scope = $1 AND owner = $2 AND fence = $3
                  AND lease_until > clock_timestamp()
                FOR UPDATE
                """,
                reservation.scope,
                reservation.owner,
                reservation._fence,
            )
            if valid is not True:
                return None
            # A row lock cannot protect an unused destination key. Serialize admissions
            # for that key across scopes before checking or modifying any records.
            await connection.execute(
                "SELECT pg_advisory_xact_lock(hashtext($1), hashtext($2))", self._lock_namespace, key
            )
            # asyncpg builds `PoolConnectionProxy`'s query methods with a metaclass, so nothing
            # static records that the object a pool yields is a `Connection`.
            if not await self._retirement_is_valid(
                connection,  # pyright: ignore[reportArgumentType]  # asyncpg's pool proxy is untyped
                reservation.scope,
                key,
                victims,
            ):
                return None
            # The reservation may have expired while waiting for the
            # destination or a victim. Consume it before changing records.
            consumed = await connection.fetchval(
                f"""
                DELETE FROM {self._admissions_table}
                WHERE scope = $1 AND owner = $2 AND fence = $3 AND lease_until > clock_timestamp()
                RETURNING TRUE
                """,
                reservation.scope,
                reservation.owner,
                reservation._fence,
            )
            if not consumed:
                return None
            if victims:
                await connection.execute(
                    f"DELETE FROM {self.table_name} WHERE scope = $1 AND key = ANY($2::text[])",
                    reservation.scope,
                    list(victims),
                )
            fence = await connection.fetchval(f"SELECT nextval('{self._fence_sequence}')")
            await connection.execute(
                f"""
                INSERT INTO {self.table_name}
                    (key, scope, snapshot_payload, record_payload, claim_owner, claim_fence, lease_until)
                VALUES (
                    $1, $2, $3, $4, $5, $6,
                    clock_timestamp() + ($7::double precision * INTERVAL '1 second')
                )
                """,
                key,
                reservation.scope,
                snapshot_payload,
                record_payload,
                reservation.owner,
                fence,
                lease_seconds,
            )
        return ClaimToken(key, reservation.owner, int(fence))

    async def abandon(self, reservation: AdmissionToken) -> bool:
        await self._initialize()
        abandoned = await self.pool.fetchval(
            f"""
            DELETE FROM {self._admissions_table}
            WHERE scope = $1 AND owner = $2 AND fence = $3
            RETURNING TRUE
            """,
            reservation.scope,
            reservation.owner,
            reservation._fence,
        )
        return abandoned is True

    async def _retirement_is_valid(
        self, connection: Connection, scope: str, key: str, victims: tuple[str, ...]
    ) -> bool:
        # Lock overlapping retirement sets in the same order across scopes.
        rows = await connection.fetch(
            f"""
            SELECT key, scope FROM {self.table_name}
            WHERE key = ANY($1::text[]) ORDER BY key FOR UPDATE
            """,
            [key, *victims],
        )
        return all(row["scope"] == scope and (row["key"] != key or key in victims) for row in rows)

    @override
    async def _create_schema(self, connection: Connection) -> None:
        await connection.execute(f"CREATE SEQUENCE IF NOT EXISTS {self._fence_sequence}")
        await connection.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {self.table_name} (
                key TEXT PRIMARY KEY,
                scope TEXT NOT NULL,
                snapshot_payload TEXT NOT NULL,
                record_payload TEXT NOT NULL,
                claim_owner TEXT,
                claim_fence BIGINT,
                lease_until TIMESTAMPTZ,
                CHECK (
                    (claim_owner IS NULL AND claim_fence IS NULL AND lease_until IS NULL)
                    OR (claim_owner IS NOT NULL AND claim_fence IS NOT NULL AND lease_until IS NOT NULL)
                )
            )
            """
        )
        await connection.execute(
            f"CREATE INDEX IF NOT EXISTS {self.table_name}_scope_idx ON {self.table_name} (scope, key)"
        )
        await connection.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {self._admissions_table} (
                scope TEXT PRIMARY KEY,
                owner TEXT NOT NULL,
                fence BIGINT NOT NULL,
                lease_until TIMESTAMPTZ NOT NULL
            )
            """
        )


def _stored_record(row: Record) -> SessionRecord:
    return SessionRecord(
        key=str(row["key"]),
        scope=str(row["scope"]),
        snapshot_payload=str(row["snapshot_payload"]),
        record_payload=str(row["record_payload"]),
    )


class PostgresScopedStore(_PostgresStore):
    """Persist scoped values with PostgreSQL-owned expiry deadlines.

    The caller owns the asyncpg pool; the store creates its tables lazily. Scope keys
    use the same encoding rules as SQLiteScopedStore.
    """

    def __init__(
        self,
        pool: Pool,
        *,
        table_name: str = SCOPED_TABLE,
        scope_encoder: Callable[[Hashable], str] | None = None,
    ) -> None:
        super().__init__(pool, table_name, SCOPED_SCHEMA_VERSION)
        self._scope_encoder = scope_encoder
        self._renew = f"""
            UPDATE {self.table_name}
            SET ttl_seconds = $3, expires_at = clock_timestamp() + ($3::double precision * INTERVAL '1 second')
            WHERE slot_name = $1 AND scope_key = $2
        """

    async def get[S: Hashable, V](self, slot: Slot[S, V], scope: S, *, touch: bool = False) -> V | None:
        scope_key = _encode_scope(scope, self._scope_encoder)
        await self._initialize()
        source = f"FROM {self.table_name} WHERE slot_name = $1 AND scope_key = $2"
        live = "(expires_at IS NULL OR expires_at > clock_timestamp())"
        if touch:
            # The row may expire while FOR UPDATE waits. Check the deadline
            # after acquiring the lock, before checking the version or renewing.
            async with self.pool.acquire() as connection, connection.transaction():
                row = await connection.fetchrow(
                    f"""
                    WITH locked AS MATERIALIZED (
                        SELECT payload, version, ttl_seconds, expires_at {source} FOR UPDATE
                    )
                    SELECT payload, version, ttl_seconds FROM locked WHERE {live}
                    """,
                    slot.name,
                    scope_key,
                )
                if row is not None and row["ttl_seconds"] is not None:
                    slot.check_version(row["version"])
                    await connection.execute(self._renew, slot.name, scope_key, row["ttl_seconds"])
        else:
            row = await self.pool.fetchrow(f"SELECT payload, version {source} AND {live}", slot.name, scope_key)
        return None if row is None else slot.decode(row["payload"], row["version"])

    async def put[S: Hashable, V](
        self,
        slot: Slot[S, V],
        scope: S,
        value: V,
        *,
        ttl: timedelta | None = None,
    ) -> None:
        scope_key = _encode_scope(scope, self._scope_encoder)
        if slot.version >= 2**31:
            msg = f"slot {slot.name!r} version exceeds the PostgreSQL limit of {2**31 - 1}"
            raise SlotVersionError(msg)
        payload = slot.encode(value)
        ttl_seconds = slot.ttl_seconds(ttl)
        await self._initialize()
        upsert = f"""
            INSERT INTO {self.table_name} AS live
                (slot_name, scope_key, payload, version)
            VALUES ($1, $2, $3, $4)
            ON CONFLICT(slot_name, scope_key) DO UPDATE SET
                payload = excluded.payload,
                version = excluded.version,
                ttl_seconds = NULL,
                expires_at = NULL
            WHERE live.version <= excluded.version OR live.expires_at <= clock_timestamp()
            RETURNING TRUE
        """
        args = (slot.name, scope_key, payload, slot.version)
        if ttl_seconds is None:
            written = await self.pool.fetchval(upsert, *args)
        else:
            # Even INSERT can wait for an uncommitted delete or a rolled
            # back insert. Start the TTL only after claiming the row.
            async with self.pool.acquire() as connection, connection.transaction():
                written = await connection.fetchval(upsert, *args)
                if written:
                    await connection.execute(self._renew, slot.name, scope_key, ttl_seconds)
        if not written:
            raise SlotVersionError.newer(slot)

    async def delete[S: Hashable, V](self, slot: Slot[S, V], scope: S) -> bool:
        scope_key = _encode_scope(scope, self._scope_encoder)
        await self._initialize()
        deleted = await self.pool.fetchval(
            f"DELETE FROM {self.table_name} WHERE slot_name = $1 AND scope_key = $2 RETURNING TRUE",
            slot.name,
            scope_key,
        )
        return deleted is True

    async def purge(self) -> int:
        await self._initialize()
        status = await self.pool.execute(
            f"DELETE FROM {self.table_name} WHERE expires_at IS NOT NULL AND expires_at <= clock_timestamp()"
        )
        return int(status.removeprefix("DELETE "))

    @override
    async def _create_schema(self, connection: Connection) -> None:
        await connection.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {self.table_name} (
                slot_name TEXT NOT NULL,
                scope_key TEXT NOT NULL,
                payload TEXT NOT NULL,
                version INTEGER NOT NULL CHECK (version > 0),
                ttl_seconds DOUBLE PRECISION,
                expires_at TIMESTAMPTZ,
                PRIMARY KEY (slot_name, scope_key),
                CHECK ((ttl_seconds IS NULL AND expires_at IS NULL) OR
                      (ttl_seconds IS NOT NULL AND expires_at IS NOT NULL))
            )
            """
        )
