"""Keep durable session records in step with live message roots.

Opening a session reserves its key, delivers a recoverable message, then saves the initial
record before replacing existing sessions. Later committed renders request checkpoints of
the whole session, including attached panels and membership.

A store claim identifies this runtime as the current writer. Periodic maintenance renews
that claim and retries pending checkpoints; losing the claim finishes the local session
so another runtime can own recovery. Store writes check the claim token to reject an old
owner after ownership changes.
"""

import asyncio
import logging
import secrets
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import override
from uuid import uuid4

import anyio
from anyio.abc import TaskStatus

from squid_reactivity.transactions import Transaction
from squid_storage import ClaimToken, DurableSessionStore
from squid_ui.ext.discord.delivery import Abandoned, Delivered, MessageDestination
from squid_ui.ext.discord.messages.root import MessageRoot
from squid_ui.ext.discord.sessions import (
    DEFAULT_ADMISSION,
    AdmissionSpec,
    MembershipResult,
    Opened,
    OpenResult,
    Rejected,
    RejectionReason,
    Session,
    SessionKey,
    SessionManager,
    SessionSnapshot,
)

from .frontend import (
    DurableFrontend,
    NotDurable,
    Promoted,
)
from .recovery import RecoveryReport, RecoverySweep
from .session_records import (
    DurableSessionCodec,
    DurableSessionRecord,
    SessionRootRecord,
    dumps_snapshot,
    encode_session_scope,
    loads_snapshot,
)
from .state import ComponentRegistry, DurableAddress, MessageRootStateError

logger = logging.getLogger(__name__)


class DurabilityHealth(StrEnum):
    """Current persistence health of one locally owned durable session."""

    HEALTHY = "healthy"
    CHECKPOINT_PENDING = "checkpoint_pending"
    CLAIM_LOST = "claim_lost"


@dataclass(frozen=True, slots=True)
class DurableRuntimeSnapshot:
    """Operational state retained by a supervised durable runtime."""

    running: bool
    shutting_down: bool
    active: tuple[tuple[str, DurabilityHealth, int], ...]
    dirty: tuple[str, ...]
    last_recovery: RecoveryReport | None


@dataclass(frozen=True, slots=True)
class PurgeResult:
    """Result of one explicitly requested durable-record purge."""

    record_key: str
    deleted: bool
    reason: str


@dataclass(frozen=True, slots=True)
class _DurableRoot:
    """How one live message root is stored: its id in the record, recipe, and message."""

    id: str
    recipe: str
    address: DurableAddress


@dataclass(slots=True)
class _ActiveSession:
    session: DurableSession
    token: ClaimToken
    expires_at: float | None
    lease_until: float
    """Monotonic time at which the claim lapses unless it is renewed."""
    roots: dict[MessageRoot, _DurableRoot]
    health: DurabilityHealth = DurabilityHealth.HEALTHY
    # Capture and save together, so a slower writer cannot land its older snapshot after a
    # newer one. Membership makes this ordinary: joins are far more frequent than attaches.
    writes: asyncio.Lock = field(default_factory=asyncio.Lock)


class _NotDurableOpen(Exception):
    def __init__(self, result: NotDurable) -> None:
        super().__init__(result.reason)
        self.result = result


class DurableSession(Session):
    """A logical session whose complete mount graph is owned by a durable runtime."""

    _durable_runtime: DurableSessionRuntime | None = None

    @property
    def health(self) -> DurabilityHealth:
        """The last known checkpoint/claim health for this session."""
        if self._durable_runtime is None:
            return DurabilityHealth.CLAIM_LOST
        return self._durable_runtime.health_for(self)

    @override
    async def attach(
        self,
        message_root: MessageRoot,
        message_destination: MessageDestination,
        *,
        recipe: str | None = None,
        actor_id: int | None = None,
        parent: MessageRoot | None = None,
    ) -> OpenResult:
        """Deliver a child using a registered restore recipe, then attempt its checkpoint.

        ``recipe`` names how to reconstruct this child after restart. Its default preserves
        the base Session.attach signature, but omitting it returns Rejected because the child
        could not be recovered. Failed promotion also returns Rejected and may happen after the
        message was delivered. A later checkpoint save failure can leave an opened child
        pending persistence, which is visible through ``health``.
        """
        runtime = self._durable_runtime
        if runtime is None:
            return Rejected((self.snapshot,), RejectionReason.SESSION_FINISHED)
        if recipe is None:
            return Rejected((self.snapshot,), RejectionReason.RECIPE_REQUIRED)
        result = await runtime._attach(
            self, message_root, message_destination, recipe=recipe, actor_id=actor_id, parent=parent
        )
        if isinstance(result, NotDurable):
            return Rejected((self.snapshot,), RejectionReason.NOT_DURABLE)
        return result

    @override
    async def join(
        self,
        user_id: int,
        *,
        when: Callable[[frozenset[int]], bool] | None = None,
        expect: frozenset[int] | None = None,
    ) -> MembershipResult:
        """Admit the user locally and attempt a checkpoint; inspect health for persistence status."""
        return await self._durably(await super().join(user_id, when=when, expect=expect))

    @override
    async def leave(self, user_id: int, *, expect: frozenset[int] | None = None) -> MembershipResult:
        """Remove the user locally and attempt a checkpoint; inspect health for persistence status."""
        return await self._durably(await super().leave(user_id, expect=expect))

    async def _durably(self, result: MembershipResult) -> MembershipResult:
        """Attempt persistence after releasing the session lifecycle lock.

        Claim loss can finish the session and reacquire that lock. Save failures are logged
        and leave CHECKPOINT_PENDING for maintenance to retry; they do not undo membership.
        Calling flush attempts another checkpoint but does not guarantee a successful save.
        """
        runtime = self._durable_runtime
        if result.committed and runtime is not None:
            await runtime._checkpoint_membership(self)
        return result


type DurableOpenResult = Opened[DurableSession] | Rejected | Abandoned | NotDurable


class DurableSessionRuntime:
    """Recover sessions at startup, then maintain their claims and saved state.

    Start ``run`` with the host task group's ``start`` method; it reports recovery results
    before accepting new work. ``components`` supplies restore recipes, ``store`` persists
    session records, and ``frontend`` reconnects those records to visible messages.
    """

    def __init__(
        self,
        *,
        sessions: SessionManager,
        components: ComponentRegistry,
        store: DurableSessionStore,
        frontend: DurableFrontend,
        owner: str | None = None,
        lease_seconds: float = 30.0,
        maintenance_interval: float | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if not 0 < lease_seconds < float("inf"):
            message = "durable session lease must be positive and finite"
            raise ValueError(message)
        interval = lease_seconds / 3 if maintenance_interval is None else maintenance_interval
        if not 0 < interval < lease_seconds:
            message = "maintenance interval must be positive and shorter than the lease"
            raise ValueError(message)
        self.sessions = sessions
        self.components = components
        self.store = store
        self.frontend = frontend
        self.owner = secrets.token_urlsafe(12) if owner is None else owner
        self.lease_seconds = lease_seconds
        self.maintenance_interval = interval
        self.clock = clock
        self._active: dict[str, _ActiveSession] = {}
        self._by_session: dict[DurableSession, _ActiveSession] = {}
        self._dirty: set[str] = set()
        self._wake = asyncio.Event()
        self._admission_lock = asyncio.Lock()
        self._generation = 0
        self._maintenance_lock = asyncio.Lock()
        self._recovery_lock = asyncio.Lock()
        self._recovering: RecoverySweep | None = None
        self._recovery_scope: anyio.CancelScope | None = None
        self._running = False
        self._shutting_down = False
        self._last_recovery: RecoveryReport | None = None

    def snapshot(self) -> DurableRuntimeSnapshot:
        """Return durable supervision and checkpoint state for diagnostics."""
        active = tuple(
            (record_id, current.session.health, len(current.session.message_roots))
            for record_id, current in sorted(self._active.items())
        )
        return DurableRuntimeSnapshot(
            self._running,
            self._shutting_down,
            active,
            tuple(sorted(self._dirty)),
            self._last_recovery,
        )

    async def flush(self) -> None:
        """Renew claims and attempt checkpoints for dirty sessions while the runtime is running.

        Save failures are logged and leave sessions at CHECKPOINT_PENDING for a later retry.
        A normal return is not proof that every snapshot was saved; inspect session health.
        Sessions that expired or lost their claim start closing. Other maintenance failures may propagate.
        """
        self._require_running()
        await self._maintain()

    async def purge(self, record_keys: Sequence[str]) -> tuple[PurgeResult, ...]:
        """Delete explicitly selected inactive records through a fresh fenced claim."""
        self._require_running()
        async with self._recovery_lock, self._maintenance_lock:
            self._require_running()
            return await self._purge(record_keys)

    async def _purge(self, record_keys: Sequence[str]) -> tuple[PurgeResult, ...]:
        results: list[PurgeResult] = []
        for record_key in dict.fromkeys(record_keys):
            if record_key in self._active:
                results.append(PurgeResult(record_key=record_key, deleted=False, reason="active in this runtime"))
                continue
            token = await self.store.claim(record_key, self.owner, self.lease_seconds)
            if token is None:
                results.append(PurgeResult(record_key=record_key, deleted=False, reason="missing or claimed elsewhere"))
                continue
            deleted = False
            try:
                deleted = await self.store.delete(token)
                results.append(PurgeResult(record_key, deleted, "deleted" if deleted else "claim expired"))
            finally:
                if not deleted:
                    await self.store.release(token)
        return tuple(results)

    async def open(
        self,
        message_root: MessageRoot,
        message_destination: MessageDestination,
        *,
        transaction: Transaction | None = None,
        recipe: str,
        key: SessionKey,
        admission: AdmissionSpec = DEFAULT_ADMISSION,
        actor_id: int | None = None,
        expires_at: float | None = None,
        capacity: int | None = None,
        quota: int | None = None,
        domain: str | None = None,
    ) -> DurableOpenResult:
        """Reserve admission, deliver, persist, and then register a durable session.

        Existing occupants remain live until the new record is saved. Discord delivery and
        storage are separate operations: failure after delivery requests cleanup of the new
        mount, but cannot make its message never have appeared. Pass the handler transaction
        to defer retirement of local incumbents until it commits.
        """
        self._require_running()
        generation = self._generation
        if not self.components.has(recipe):
            message = f"durable component {recipe!r} is not registered"
            raise MessageRootStateError(message)
        scope = encode_session_scope(key)
        reservation = await self.store.reserve(scope, self.owner, self.lease_seconds)
        if reservation is None:
            return Rejected((), RejectionReason.ADMISSION_BUSY)
        consumed = False
        not_durable: NotDurable | None = None
        try:
            stored = await self.store.inspect(reservation)
            if stored is None:
                return Rejected((), RejectionReason.ADMISSION_BUSY)
            remote = tuple(loads_snapshot(record.snapshot_payload, local=False) for record in stored)
            now = datetime.now(UTC)
            snapshot = SessionSnapshot(str(uuid4()), now, key, actor_id, durable=True, local=True)

            async def persist(
                newcomer: Session,
                delivered: Delivered,
                victims: tuple[SessionSnapshot, ...],
            ) -> None:
                nonlocal consumed, not_durable
                promoted = await self.frontend.promote(message_root, delivered.result)
                if isinstance(promoted, NotDurable):
                    not_durable = promoted
                    raise _NotDurableOpen(promoted)
                assert isinstance(promoted, Promoted)
                roots = {message_root: _DurableRoot("root", recipe, promoted.address)}
                record = self._capture(newcomer, roots, expires_at)
                # Persist the live session projection; the opening request has no participants yet.
                # Publishing that empty projection could authorize another user's replacement.
                async with self._admission_lock:
                    if generation != self._generation or self._shutting_down:
                        message = "durable session runtime stopped during admission"
                        raise RuntimeError(message)
                    # Once the store accepts this admission, its claim must reach the
                    # runtime even if the opening task is being cancelled.
                    with anyio.CancelScope(shield=True):
                        token = await self.store.commit(
                            reservation,
                            key=snapshot.id,
                            snapshot_payload=dumps_snapshot(newcomer.snapshot),
                            record_payload=DurableSessionCodec.dumps(record),
                            victims=tuple(victim.id for victim in victims if victim.durable),
                            lease_seconds=self.lease_seconds,
                        )
                        if token is None:
                            message = "durable admission was lost before the first snapshot committed"
                            raise MessageRootStateError(message)
                        consumed = True
                        assert isinstance(newcomer, DurableSession)
                        active = self._bind(newcomer, token, expires_at=expires_at, roots=roots)
                        if message_root.finished:
                            # Shutdown may have fired its callbacks while the store committed.
                            await self._finish_record(active)

            try:
                return await self.sessions._open_coordinated(
                    message_root,
                    message_destination,
                    key=key,
                    admission=admission,
                    actor_id=actor_id,
                    snapshot=snapshot,
                    remote_occupants=remote,
                    before_registration=persist,
                    transaction=transaction,
                    session_type=DurableSession,
                    capacity=capacity,
                    quota=quota,
                    domain=domain,
                )
            except _NotDurableOpen:
                assert not_durable is not None
                return not_durable
        finally:
            if not consumed:
                with anyio.CancelScope(shield=True):
                    await self.store.abandon(reservation)

    async def run(
        self,
        *,
        task_status: TaskStatus[RecoveryReport] = anyio.TASK_STATUS_IGNORED,
    ) -> None:
        """Supervise recovery, claim renewal, and checkpoints until cancelled.

        Times and lease deadlines use epoch seconds from ``clock``. Shutdown stops supervision,
        saves pending changes, and releases claims; it does not finish the live message roots. The host
        must close its sessions and UI execution runtime as part of its own shutdown.
        """
        if self._running:
            message = "durable session runtime is already running"
            raise RuntimeError(message)
        self._running = True
        self._generation += 1
        self._shutting_down = False
        try:
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(self._supervise)
                report = await self.recover()
                task_status.started(report)
        finally:
            self._shutting_down = True
            # Cancellation stops supervision, but releasing leases and detaching the
            # live sessions must finish before their execution host shuts down.
            if self._recovery_scope is not None:
                self._recovery_scope.cancel()
            with anyio.CancelScope(shield=True):
                async with self._admission_lock, self._recovery_lock, self._maintenance_lock:
                    await self._release_sessions()

    async def _supervise(self) -> None:
        while True:
            with anyio.move_on_after(self.maintenance_interval):
                await self._wake.wait()
            self._wake.clear()
            await self._maintain()

    async def _release_sessions(self) -> None:
        for active in tuple(self._active.values()):
            # Cancelling maintenance can interrupt the save of the latest change.
            if active.token.key in self._dirty and not active.session.root.finished:
                await self._checkpoint(active)
            try:
                await self.store.release(active.token)
            except Exception:
                logger.exception("could not release durable session claim %s", active.token.key)
            active.session._durable_runtime = None
        self._active.clear()
        self._by_session.clear()
        self._dirty.clear()
        self._running = False

    async def recover(self) -> RecoveryReport:
        """Reconnect available records that this runtime does not already own."""
        self._require_running()
        async with self._recovery_lock:
            self._require_running()
            sweep = RecoverySweep(self.store, self.components, self.frontend, self.clock)
            with anyio.CancelScope() as scope:
                self._recovery_scope = scope
                self._recovering = sweep
                try:
                    self._last_recovery = await sweep.run(
                        owned=self._active.keys(),
                        owner=self.owner,
                        lease_seconds=self.lease_seconds,
                        adopt=self._adopt_recovered,
                    )
                    return self._last_recovery
                finally:
                    self._recovery_scope = None
                    self._recovering = None
            message = "durable session runtime stopped during recovery"
            raise RuntimeError(message)

    def _adopt_recovered(
        self,
        token: ClaimToken,
        record: DurableSessionRecord,
        snapshot: SessionSnapshot,
        by_id: Mapping[str, MessageRoot],
    ) -> None:
        self._require_running()
        root_state = record.message_roots[0]
        root = by_id[root_state.id]
        attachments = tuple(
            (by_id[state.id], by_id[state.parent_id], state.actor_id)
            for state in record.message_roots[1:]
            if state.parent_id is not None
        )
        session = self.sessions._register_recovered(
            root,
            key=record.key,
            actor_id=record.actor_id,
            snapshot=snapshot,
            attachments=attachments,
            session_type=DurableSession,
            members=record.members,
            capacity=record.capacity,
            quota=record.quota,
            domain=record.domain,
        )
        active = self._bind(
            session,
            token,
            expires_at=record.expires_at,
            roots={
                by_id[state.id]: _DurableRoot(state.id, state.state.component_key, state.address)
                for state in record.message_roots
            },
        )
        self._request_checkpoint(active)

    def health_for(self, session: DurableSession) -> DurabilityHealth:
        active = self._by_session.get(session)
        if active is None:
            return DurabilityHealth.CLAIM_LOST
        return active.health

    async def _checkpoint_membership(self, session: DurableSession) -> None:
        """Persist a membership change immediately rather than waiting for maintenance."""
        active = self._by_session.get(session)
        if active is None:
            return
        await self._checkpoint(active)

    async def _attach(
        self,
        session: DurableSession,
        message_root: MessageRoot,
        message_destination: MessageDestination,
        *,
        recipe: str,
        actor_id: int | None,
        parent: MessageRoot | None,
    ) -> Opened[DurableSession] | Rejected | Abandoned | NotDurable:
        self._require_running()
        if not self.components.has(recipe):
            message = f"durable component {recipe!r} is not registered"
            raise MessageRootStateError(message)
        parent = session.root if parent is None else parent
        async with session._deliver_attachment(
            message_root, message_destination, parent=parent, actor_id=actor_id
        ) as result:
            if not isinstance(result, Delivered):
                return result
            promoted = await self.frontend.promote(message_root, result.result)
            if message_root._lifetime.closed or not session._accepts_attachment(parent):
                return Rejected((session.snapshot,), RejectionReason.SESSION_FINISHED)
            if isinstance(promoted, NotDurable):
                return promoted
            active = self._active_for(session)
            session._attach_existing(message_root, parent=parent, actor_id=actor_id)
            active.roots[message_root] = _DurableRoot(str(uuid4()), recipe, promoted.address)
            self._observe(active, message_root)
        await self._checkpoint(active)
        return Opened(session, result)

    def _bind(
        self,
        session: DurableSession,
        token: ClaimToken,
        *,
        expires_at: float | None,
        roots: dict[MessageRoot, _DurableRoot],
    ) -> _ActiveSession:
        active = _ActiveSession(session, token, expires_at, time.monotonic() + self.lease_seconds, roots)
        self._active[token.key] = active
        self._by_session[session] = active
        session._durable_runtime = self
        for message_root in session.message_roots:
            self._observe(active, message_root)
        return active

    def _observe(self, active: _ActiveSession, message_root: MessageRoot) -> None:
        def committed(_: MessageRoot) -> None:
            self._request_checkpoint(active)

        async def finished(finished_root: MessageRoot) -> None:
            if finished_root is active.session.root:
                await self._finish_record(active)
                return
            active.roots.pop(finished_root, None)
            self._request_checkpoint(active)

        message_root.on_committed(committed)
        message_root.on_finish(finished)

    def _request_checkpoint(self, active: _ActiveSession) -> None:
        record_id = active.token.key
        if self._active.get(record_id) is not active:
            return
        active.health = DurabilityHealth.CHECKPOINT_PENDING
        self._dirty.add(record_id)
        self._wake.set()

    async def _maintain(self) -> None:
        async with self._maintenance_lock:
            sweep = self._recovering
            if sweep is not None and (token := sweep.claim) is not None:
                try:
                    await self.store.renew(token, self.lease_seconds)
                except Exception:
                    logger.exception("could not renew recovering session claim %s", token.key)
            for record_id, active in tuple(self._active.items()):
                if active.expires_at is not None and active.expires_at <= self.clock():
                    # Cleanup can be slow or fail, and the other claims still need renewing.
                    await active.session.finish(wait=False)
                started = time.monotonic()
                try:
                    renewed = await self.store.renew(active.token, self.lease_seconds)
                except Exception:
                    logger.exception("could not renew durable session claim %s", record_id)
                    # The store never answered, so the claim holds until its lease runs out.
                    renewed = time.monotonic() < active.lease_until
                else:
                    active.lease_until = started + self.lease_seconds
                if not renewed:
                    await self._lose_claim(active)
            for record_id in tuple(sorted(self._dirty)):
                if (active := self._active.get(record_id)) is not None:
                    await self._checkpoint(active)

    async def _checkpoint(self, active: _ActiveSession) -> bool:
        try:
            async with active.writes:
                if self._active.get(active.token.key) is not active:
                    return False
                self._dirty.discard(active.token.key)
                record = self._capture(active.session, active.roots, active.expires_at)
                saved = await self.store.save(
                    active.token,
                    dumps_snapshot(active.session.snapshot),
                    DurableSessionCodec.dumps(record),
                )
            if not saved:
                await self._lose_claim(active)
                return False
        except anyio.get_cancelled_exc_class():
            self._request_checkpoint(active)
            raise
        except Exception:
            if self._active.get(active.token.key) is active:
                active.health = DurabilityHealth.CHECKPOINT_PENDING
                self._dirty.add(active.token.key)
            logger.exception("could not checkpoint durable session %s", active.token.key)
            return False
        if active.token.key not in self._dirty:
            active.health = DurabilityHealth.HEALTHY
        return True

    def _capture(
        self, session: Session, roots: Mapping[MessageRoot, _DurableRoot], expires_at: float | None
    ) -> DurableSessionRecord:
        # `Session.key` is `Hashable | None` because an ad-hoc session need not be keyed. A
        # durable one always is: the key is how recovery finds the record again.
        if not isinstance(session.key, SessionKey):
            message = f"durable session {session.id} has no session key to checkpoint against"
            raise MessageRootStateError(message)
        message_roots = tuple(
            SessionRootRecord(
                roots[message_root].id,
                self.components.capture(message_root, roots[message_root].recipe),
                roots[message_root].address,
                None if (parent := session.parent_of(message_root)) is None else roots[parent].id,
                session.actor_for(message_root),
            )
            for message_root in session.message_roots
        )
        return DurableSessionRecord(
            DurableSessionCodec.protocol,
            session.id,
            session.key,
            session.snapshot.actor_id,
            session.opened_at.timestamp(),
            expires_at,
            message_roots,
            members=session.members,
            capacity=session.capacity,
            quota=session.quota,
            domain=session.domain,
        )

    def _detach(self, active: _ActiveSession) -> bool:
        # Hooks on old roots can still fire after the same record has been reclaimed.
        if self._active.get(active.token.key) is not active:
            return False
        del self._active[active.token.key]
        del self._by_session[active.session]
        self._dirty.discard(active.token.key)
        active.session._durable_runtime = None
        return True

    async def _finish_record(self, active: _ActiveSession) -> None:
        if not self._detach(active):
            return
        if self._shutting_down:
            await self.store.release(active.token)
            return
        if not await self.store.delete(active.token):
            active.health = DurabilityHealth.CLAIM_LOST

    async def _lose_claim(self, active: _ActiveSession) -> None:
        if self._detach(active):
            active.health = DurabilityHealth.CLAIM_LOST
            await active.session.finish(wait=False)

    def _active_for(self, session: DurableSession) -> _ActiveSession:
        active = self._by_session.get(session)
        if active is None:
            message = "durable session no longer owns its record"
            raise MessageRootStateError(message)
        return active

    def _require_running(self) -> None:
        if not self._running or self._shutting_down:
            message = "durable sessions can open only while their runtime is supervised"
            raise RuntimeError(message)
