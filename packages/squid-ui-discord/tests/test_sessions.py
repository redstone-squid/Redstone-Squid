"""UI sessions group a primary message root and its attached child roots under one lifetime.

These tests cover opening and replacing sessions, closing the attachment tree, and admitting
members. A session-key limit controls how many sessions share a key; capacity and quota control
membership. Attachments here are child message roots, such as dialogs.
"""

from typing import Any, override

import anyio
import pytest

import squid_ui as ui
import squid_ui.ext.discord
import squid_ui.ext.discord.messages.contracts
from squid_ui.ext.discord import CloseReason, Everyone, SessionKey, SessionManager
from squid_ui.ext.discord.primitives import Button, Heading, Row
from squid_ui.ext.discord.sessions import (
    AdmissionSpec,
    MembershipStatus,
    Opened,
    OpenResult,
    ProtectCrossUserAttachments,
    Reject,
    Rejected,
    RejectionReason,
    Unprotected,
)
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import AsyncCallRecorder, message_harness


class Panel(ui.Component[ComponentsV2Target]):
    @override
    def render(self):
        return [Heading("Panel"), Row((Button(label="Go", on_click=self._noop, key="go"),))]

    async def _noop(self, event: ui.PressEvent) -> None:
        return None


def a_root() -> squid_ui.ext.discord.MessageRoot:
    return squid_ui.ext.discord.MessageRoot(Panel(), access=Everyone(), timeout=None)


_DEFAULT_MESSAGE = object()


def to_message(message: Any = _DEFAULT_MESSAGE) -> squid_ui.ext.discord.delivery.MessageDestination:
    """Return a destination using a fresh harness by default; explicit None yields no edit handle."""
    delivered = message_harness() if message is _DEFAULT_MESSAGE else message

    async def send(
        payload: squid_ui.ext.discord.messages.payload.MessagePayload,
    ) -> squid_ui.ext.discord.delivery.DeliveryResult:
        handle = None if delivered is None else squid_ui.ext.discord.delivery.handle_for(delivered)
        return squid_ui.ext.discord.delivery.DeliveryResult(delivered, handle)

    return send


def slowly() -> squid_ui.ext.discord.delivery.MessageDestination:
    """Yield during delivery so concurrent admissions can pass their preliminary checks."""

    async def send(
        payload: squid_ui.ext.discord.messages.payload.MessagePayload,
    ) -> squid_ui.ext.discord.delivery.DeliveryResult:
        await anyio.sleep(0)
        message = message_harness()
        return squid_ui.ext.discord.delivery.DeliveryResult(message, squid_ui.ext.discord.delivery.handle_for(message))

    return send


def failing(error: Exception) -> squid_ui.ext.discord.delivery.MessageDestination:
    async def send(
        payload: squid_ui.ext.discord.messages.payload.MessagePayload,
    ) -> squid_ui.ext.discord.delivery.DeliveryResult:
        raise error

    return send


KEY = SessionKey.user_guild("panel", 7, 42)


class TestResults:
    async def test_rejected_carries_occupants_and_reason_without_delivering(self) -> None:
        manager = SessionManager()
        first = await manager.open(a_root(), to_message(), key=KEY)
        destination = AsyncCallRecorder()

        result = await manager.open(
            a_root(),
            destination,
            key=KEY,
            admission=AdmissionSpec(collision=Reject()),
        )

        assert isinstance(first, Opened)
        assert result == Rejected((first.session.snapshot,), RejectionReason.COLLISION)
        destination.assert_not_awaited()


class TestReplacement:
    async def test_same_actor_replaces_the_oldest_incumbent(self) -> None:
        manager = SessionManager()
        first_root, second_root = a_root(), a_root()
        first = await manager.open(first_root, to_message(), key=KEY, actor_id=7)

        second = await manager.open(second_root, to_message(), key=KEY, actor_id=7)

        assert isinstance(first, Opened) and isinstance(second, Opened)
        assert first_root.finished
        assert first_root.close_reason is CloseReason.REPLACED
        assert manager.get(KEY) == (second.session,)

    async def test_incumbent_survives_a_failed_send(self) -> None:
        manager = SessionManager()
        first = await manager.open(a_root(), to_message(), key=KEY)

        with pytest.raises(RuntimeError, match="gateway"):
            await manager.open(a_root(), failing(RuntimeError("gateway is down")), key=KEY)

        assert isinstance(first, Opened)
        assert not first.session.root.finished
        assert manager.get(KEY) == (first.session,)

    async def test_cross_user_replacement_is_protected_by_default(self) -> None:
        manager = SessionManager()
        first = await manager.open(a_root(), to_message(), key=KEY, actor_id=7)

        result = await manager.open(a_root(), to_message(), key=KEY, actor_id=8)

        assert isinstance(first, Opened)
        assert result == Rejected((first.session.snapshot,), RejectionReason.PROTECTED)


class TestCardinality:
    async def test_limit_greater_than_one_replaces_only_the_oldest_needed_session(self) -> None:
        manager = SessionManager()
        admission = AdmissionSpec(limit=2, replacement=Unprotected())
        message_roots = [a_root() for _ in range(3)]
        results = [
            await manager.open(message_root, to_message(), key=KEY, admission=admission)
            for message_root in message_roots
        ]

        assert all(isinstance(result, Opened) for result in results)
        assert message_roots[0].finished
        assert not message_roots[1].finished and not message_roots[2].finished
        assert tuple(session.root for session in manager.get(KEY)) == tuple(message_roots[1:])


class TestAttachments:
    async def test_finish_is_depth_first_across_the_attachment_tree(self) -> None:
        manager = SessionManager()
        opened = await manager.open(a_root(), to_message(), key=KEY)
        assert isinstance(opened, Opened)
        session = opened.session
        child, grandchild = a_root(), a_root()
        await session.attach(child, to_message())
        await session.attach(grandchild, to_message(), parent=child)
        order: list[str] = []
        grandchild.on_finish(lambda _: _note(order, "grandchild"))
        child.on_finish(lambda _: _note(order, "child"))
        session.root.on_finish(lambda _: _note(order, "root"))

        await session.finish()

        assert order == ["grandchild", "child", "root"]
        assert manager.get(KEY) == ()

    async def test_foreign_attachment_actor_protects_replacement(self) -> None:
        manager = SessionManager()
        first = await manager.open(a_root(), to_message(), key=KEY, actor_id=7)
        assert isinstance(first, Opened)
        await first.session.attach(a_root(), to_message(), actor_id=8)

        result = await manager.open(
            a_root(),
            to_message(),
            key=KEY,
            actor_id=7,
            admission=AdmissionSpec(replacement=ProtectCrossUserAttachments()),
        )

        assert result == Rejected((first.session.snapshot,), RejectionReason.PROTECTED)


class TestMembership:
    async def test_join_admits_below_capacity_and_reports_the_remaining_slots(self) -> None:
        manager = SessionManager()
        opened = await manager.open(a_root(), to_message(), key=KEY, actor_id=7, capacity=3)
        assert isinstance(opened, Opened)

        result = await opened.session.join(8)

        assert result.status is MembershipStatus.JOINED
        assert result.committed
        assert result.members == frozenset({7, 8})
        assert result.remaining_capacity == 1

    async def test_join_at_capacity_refuses_without_mutating(self) -> None:
        manager = SessionManager()
        opened = await manager.open(a_root(), to_message(), key=KEY, actor_id=7, capacity=1)
        assert isinstance(opened, Opened)

        result = await opened.session.join(8)

        assert result.status is MembershipStatus.AT_CAPACITY
        assert result.remaining_capacity == 0
        assert opened.session.members == frozenset({7})

    async def test_concurrent_joins_admit_exactly_one_into_the_final_slot(self) -> None:
        """Concurrent tasks must share the capacity check and membership update.

        The local implementation currently has no await inside the lock; this also protects
        the final-slot rule if that implementation changes. The durable membership tests in
        test_durable_runtime.py also exercise checkpointing, which does await.
        """
        manager = SessionManager()
        opened = await manager.open(a_root(), to_message(), key=KEY, actor_id=7, capacity=2)
        assert isinstance(opened, Opened)
        results: list[MembershipStatus] = []

        async def contend(user_id: int) -> None:
            results.append((await opened.session.join(user_id)).status)

        async with anyio.create_task_group() as tasks:
            for user_id in (8, 9, 10):
                tasks.start_soon(contend, user_id)

        assert results.count(MembershipStatus.JOINED) == 1
        assert results.count(MembershipStatus.AT_CAPACITY) == 2
        assert len(opened.session.members) == 2


class TestQuota:
    """Capacity caps users per session; quota caps sessions per user."""

    GUILD_ONE = SessionKey.guild("game", 1)
    GUILD_TWO = SessionKey.guild("game", 2)

    async def test_a_quota_refuses_a_second_session_in_the_same_domain(self) -> None:
        manager = SessionManager()
        first = await manager.open(a_root(), to_message(), key=self.GUILD_ONE, actor_id=7, quota=1)
        assert isinstance(first, Opened)
        second_root = a_root()

        second = await manager.open(second_root, to_message(), key=self.GUILD_TWO, actor_id=7, quota=1)

        assert isinstance(second, Rejected)
        assert second.reason is RejectionReason.QUOTA_REACHED
        assert second_root.handle is None
        assert len(tuple(manager.active())) == 1

    async def test_a_finished_session_frees_the_quota(self) -> None:
        manager = SessionManager()
        first = await manager.open(a_root(), to_message(), key=self.GUILD_ONE, actor_id=7, quota=1)
        assert isinstance(first, Opened)
        await first.session.finish()

        second = await manager.open(a_root(), to_message(), key=self.GUILD_TWO, actor_id=7, quota=1)

        assert isinstance(second, Opened)

    async def test_racing_opens_for_one_user_admit_exactly_one(self) -> None:
        """The advisory check passes in both, so only the commit-time lock can settle it."""
        manager = SessionManager()
        results: list[OpenResult] = []

        async def contend(key: SessionKey) -> None:
            results.append(await manager.open(a_root(), slowly(), key=key, actor_id=7, quota=1))

        async with anyio.create_task_group() as tasks:
            for key in (self.GUILD_ONE, self.GUILD_TWO):
                tasks.start_soon(contend, key)

        assert sum(isinstance(result, Opened) for result in results) == 1
        assert sum(isinstance(result, Rejected) for result in results) == 1
        assert len(tuple(manager.active())) == 1


class TestRacesAndCleanup:
    async def test_close_all_finishes_keyed_and_keyless_sessions(self) -> None:
        manager = SessionManager()
        keyed = await manager.open(a_root(), to_message(), key=KEY)
        keyless = await manager.open(a_root(), to_message())
        assert isinstance(keyed, Opened) and isinstance(keyless, Opened)

        await manager.close_all()

        assert keyed.session.root.finished and keyless.session.root.finished
        assert tuple(manager.active()) == ()


async def _note(order: list[str], label: str) -> None:
    order.append(label)
