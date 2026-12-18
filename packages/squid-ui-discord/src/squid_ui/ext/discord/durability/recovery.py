"""Claim stored session graphs, reconnect their roots, and hand live claims to supervision."""

import logging
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace

import anyio

from squid_storage import ClaimToken, DurableSessionStore, SessionRecord
from squid_ui.ext.discord.messages.root import MessageRoot
from squid_ui.ext.discord.sessions import SessionKey, SessionSnapshot

from .frontend import DurableFrontend, Missing, Reconnected, RecoveredBinding, Unreachable
from .session_records import (
    DurableSessionCodec,
    DurableSessionRecord,
    SessionRootRecord,
    encode_session_scope,
    loads_snapshot,
)
from .state import ComponentRegistry, DurableAddress, MessageRootStateError, RestoreContext

logger = logging.getLogger(__name__)

type AdoptSession = Callable[[ClaimToken, DurableSessionRecord, SessionSnapshot, Mapping[str, MessageRoot]], None]


@dataclass(frozen=True, slots=True)
class RecoveryItem:
    """Sanitized result for one durable record in a recovery sweep."""

    record_key: str
    session_key: SessionKey | None
    addresses: tuple[DurableAddress, ...]
    reason: str


@dataclass(frozen=True, slots=True)
class RecoveryReport:
    """Recorded outcomes from a recovery sweep.

    Reconstruction failures are classified per record. Store listing, claim acquisition,
    or cleanup failures can still escape and abort the sweep.
    """

    restored: tuple[RecoveryItem, ...] = ()
    missing: tuple[RecoveryItem, ...] = ()
    expired: tuple[RecoveryItem, ...] = ()
    unreachable: tuple[RecoveryItem, ...] = ()
    incompatible: tuple[RecoveryItem, ...] = ()
    failed: tuple[RecoveryItem, ...] = ()
    claimed_elsewhere: tuple[RecoveryItem, ...] = ()


@dataclass(slots=True)
class RecoverySweep:
    store: DurableSessionStore
    components: ComponentRegistry
    frontend: DurableFrontend
    clock: Callable[[], float]
    claim: ClaimToken | None = field(default=None, init=False)

    restored: list[RecoveryItem] = field(default_factory=list)
    missing: list[RecoveryItem] = field(default_factory=list)
    expired: list[RecoveryItem] = field(default_factory=list)
    unreachable: list[RecoveryItem] = field(default_factory=list)
    incompatible: list[RecoveryItem] = field(default_factory=list)
    failed: list[RecoveryItem] = field(default_factory=list)
    claimed_elsewhere: list[RecoveryItem] = field(default_factory=list)

    def freeze(self) -> RecoveryReport:
        return RecoveryReport(
            restored=tuple(self.restored),
            missing=tuple(self.missing),
            expired=tuple(self.expired),
            unreachable=tuple(self.unreachable),
            incompatible=tuple(self.incompatible),
            failed=tuple(self.failed),
            claimed_elsewhere=tuple(self.claimed_elsewhere),
        )

    async def run(
        self, *, owned: Collection[str], owner: str, lease_seconds: float, adopt: AdoptSession
    ) -> RecoveryReport:
        for listed in await self.store.list():
            if listed.key in owned:
                continue
            token = await self.store.claim(listed.key, owner, lease_seconds)
            if token is None:
                self.claimed_elsewhere.append(_item_from_stored(listed, ""))
                continue
            self.claim = token
            try:
                await self._restore(token, lease_seconds, adopt)
            finally:
                self.claim = None
        return self.freeze()

    async def _restore(self, token: ClaimToken, lease_seconds: float, adopt: AdoptSession) -> None:
        roots: dict[str, MessageRoot] = {}
        item = RecoveryItem(token.key, None, (), "")
        adopted = False
        deleted = False
        try:
            # Listing discovers keys. Another writer may checkpoint or replace the
            # record before the claim, so only restore the value read after acquisition.
            stored = await self.store.load(token.key)
            if stored is None:
                self.missing.append(replace(item, reason="record disappeared after claim"))
                return
            item = _item_from_stored(stored, "")
            record, snapshot = _decode_record(stored)
            item = _item_from_record(record, "")
            if record.expires_at is not None and record.expires_at <= self.clock():
                deleted = await self._delete(token, item, self.expired, "session expired before recovery")
                return

            for state in record.message_roots:
                context = RestoreContext(
                    record.id,
                    record.key,
                    record.actor_id,
                    state.actor_id,
                    state.address,
                    record.expires_at,
                    state.parent_id,
                )
                roots[state.id] = self.components.restore(state.state, context)

            remaining = await self._reconnect(record, roots)
            if isinstance(remaining, Unreachable):
                self.unreachable.append(replace(item, reason="; ".join(remaining.reasons)))
                return
            if isinstance(remaining, Missing):
                deleted = await self._delete(token, item, self.missing, "; ".join(remaining.reasons))
                return

            # Discord I/O may outlast the lease. Verify ownership before registering handlers.
            if not await self.store.renew(token, lease_seconds):
                self.claimed_elsewhere.append(replace(item, reason="claim lost during recovery"))
                return
            adopt(token, replace(record, message_roots=remaining), snapshot, roots)
            adopted = True
            self.restored.append(replace(item, reason="restored"))
        except MessageRootStateError as error:
            self.incompatible.append(_with_reason(item, error))
        except Exception as error:
            logger.exception("could not recover durable session %s", token.key)
            self.failed.append(_with_reason(item, error))
        finally:
            if not adopted:
                # Finishing logs its own failures, so the claim is always released.
                with anyio.CancelScope(shield=True):
                    await _finish_roots(tuple(roots.values()))
                    if not deleted:
                        await self.store.release(token)

    async def _delete(self, token: ClaimToken, item: RecoveryItem, outcome: list[RecoveryItem], reason: str) -> bool:
        if await self.store.delete(token):
            outcome.append(replace(item, reason=reason))
            return True
        self.claimed_elsewhere.append(replace(item, reason="claim lost during recovery"))
        return False

    async def _reconnect(
        self,
        record: DurableSessionRecord,
        roots: dict[str, MessageRoot],
    ) -> tuple[SessionRootRecord, ...] | Missing | Unreachable:
        remaining = record.message_roots
        while True:
            result = await self.frontend.reconnect(
                tuple(RecoveredBinding(state.id, roots[state.id], state.address) for state in remaining)
            )
            if isinstance(result, Unreachable):
                return result
            if isinstance(result, Reconnected):
                if set(result.record_message_root_ids) != set(roots):
                    message = "frontend did not reconnect the complete session graph"
                    raise MessageRootStateError(message)
                return remaining
            missing = set(result.record_message_root_ids)
            if not missing or not missing.issubset(roots):
                message = "frontend reported missing roots outside the session graph"
                raise MessageRootStateError(message)
            if remaining[0].id in missing:
                return result
            pruned = _descendants({state.id: state for state in remaining}, missing)
            remaining = tuple(state for state in remaining if state.id not in pruned)
            await _finish_roots(tuple(root for root_id, root in roots.items() if root_id in pruned))
            for root_id in pruned:
                del roots[root_id]


def _decode_record(stored: SessionRecord) -> tuple[DurableSessionRecord, SessionSnapshot]:
    record = DurableSessionCodec.loads(stored.record_payload)
    snapshot = loads_snapshot(stored.snapshot_payload, local=True)
    if (
        stored.key != record.id
        or stored.scope != encode_session_scope(record.key)
        or snapshot.id != record.id
        or snapshot.key != record.key
        or snapshot.members != record.members
    ):
        message = "stored session identity does not match its durable record"
        raise MessageRootStateError(message)
    return record, snapshot


def _item_from_stored(record: SessionRecord, reason: str) -> RecoveryItem:
    try:
        snapshot = loads_snapshot(record.snapshot_payload, local=False)
    except MessageRootStateError:
        return RecoveryItem(record.key, None, (), reason)
    return RecoveryItem(record.key, snapshot.key if isinstance(snapshot.key, SessionKey) else None, (), reason)


def _item_from_record(record: DurableSessionRecord, reason: str) -> RecoveryItem:
    return RecoveryItem(
        record.id, record.key, tuple(message_root.address for message_root in record.message_roots), reason
    )


def _with_reason(item: RecoveryItem, error: Exception) -> RecoveryItem:
    reason = f"{type(error).__name__}: {error}".replace("\n", " ")[:240]
    return RecoveryItem(item.record_key, item.session_key, item.addresses, reason)


def _descendants(states: dict[str, SessionRootRecord], roots: set[str]) -> set[str]:
    descendants = set(roots)
    changed = True
    while changed:
        changed = False
        for state in states.values():
            if state.parent_id in descendants and state.id not in descendants:
                descendants.add(state.id)
                changed = True
    return descendants


async def _finish_roots(message_roots: Sequence[MessageRoot]) -> None:
    for message_root in reversed(tuple(message_roots)):
        try:
            await message_root.finish(disable=False)
        except Exception:
            logger.exception("could not tear down an unregistered recovered mount %s", message_root.id)
