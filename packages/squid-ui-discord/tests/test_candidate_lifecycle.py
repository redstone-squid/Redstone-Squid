"""Candidates settle across delivery, cancellation, and terminal view lifetimes."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, override

import anyio
import pytest

from squid_ui import Component, LayoutNode, PressEvent, action, state
from squid_ui import actions as build_actions
from squid_ui.errors import LayoutInvariantError
from squid_ui.ext.discord import Everyone, MessageRoot, RenewEphemeral, delivery
from squid_ui.ext.discord.messages import delivery as message_delivery
from squid_ui.ext.discord.messages.candidates import _Candidate, _PlannedRender
from squid_ui.ext.discord.messages.contracts import MessageRootStatus
from squid_ui.ext.discord.messages.payload import MessagePayload
from squid_ui.ext.discord.messages.publication import _Message
from squid_ui.ext.discord.messages.reconciliation import _DeliveryReport
from squid_ui.ext.discord.messages.scheduler import MessageRootScheduler
from squid_ui.ext.discord.primitives import Text
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import delivered_to, interaction_harness, message_harness
from squid_ui.profiling import NOOP_OPERATION, PresentationStatus


class Counter(Component[ComponentsV2Target]):
    count: int = state(0)

    @override
    def render(self) -> Text:
        return Text(str(self.count))


def capture_draws(
    root: MessageRoot, monkeypatch: pytest.MonkeyPatch, *, renewal: bool = False
) -> list[_Candidate[Any]]:
    """Record the root's application draws, or with `renewal` its renewal-screen draws."""
    candidates: list[_Candidate[Any]] = []
    draw = root._presenter.draw

    def capture(planned: _PlannedRender[Any], **kwargs: Any) -> _Candidate[Any]:
        candidate = draw(planned, **kwargs)
        if candidate.renewal is renewal:
            candidates.append(candidate)
        return candidate

    monkeypatch.setattr(root._presenter, "draw", capture)
    return candidates


def capture_renewals(root: MessageRoot, monkeypatch: pytest.MonkeyPatch) -> list[_Candidate[Any]]:
    return capture_draws(root, monkeypatch, renewal=True)


async def test_superseding_a_staged_view_settles_its_candidate() -> None:
    root = MessageRoot(Counter(), access=Everyone(), timeout=None)
    root._presenter.stage_view()
    first = root._presenter.publication.pending
    assert first is not None

    root._presenter.stage_view()
    second = root._presenter.publication.pending

    assert first.settled and first.views[0].is_finished()
    assert second is not None and not second.settled
    with pytest.raises(LayoutInvariantError, match="already settled"):
        root._presenter.publication.discard(first)

    await root.send(delivered_to(message_harness()))

    assert second.settled and second.views[0].is_finished()
    assert root.generation == 3
    assert root._presenter.publication.pending is None


@pytest.mark.parametrize("delivered", [False, True])
async def test_teardown_settles_a_staged_view(delivered: bool) -> None:
    root = MessageRoot(Counter(), access=Everyone(), timeout=None)
    if delivered:
        await root.send(delivered_to(message_harness()))
    root._presenter.stage_view()
    candidate = root._presenter.publication.pending
    assert candidate is not None

    await root.finish(disable=delivered)

    assert candidate.settled and candidate.views[0].is_finished()
    assert root._presenter.publication.pending is None
    assert root._subscriptions.staged is None


async def test_failed_commit_releases_stage_only_ownership_before_teardown() -> None:
    class FailingMount(Counter):
        @override
        def on_mount(self) -> None:
            raise RuntimeError("mount failed")

    root = MessageRoot(FailingMount(), access=Everyone(), timeout=None)
    root._presenter.stage_view()
    candidate = root._presenter.publication.pending
    assert candidate is not None

    with pytest.raises(ExceptionGroup, match="component lifecycle hooks failed"):
        root._presenter.publication.commit(
            candidate, _DeliveryReport(committable=True, written=frozenset({0}), interaction_written=False)
        )

    assert candidate.settled
    assert root._presenter.publication.pending is None
    await root.finish(disable=False)


async def test_cancelling_send_discards_the_candidate_and_allows_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    root = MessageRoot(Counter(), access=Everyone(), timeout=None)
    candidates = capture_draws(root, monkeypatch)

    with anyio.CancelScope() as scope:

        async def cancelled_destination(payload: MessagePayload) -> delivery.DeliveryResult:
            assert payload.view is candidates[0].views[0]
            scope.cancel()
            await anyio.lowlevel.checkpoint()
            raise AssertionError("the destination should have been cancelled")

        await root.send(cancelled_destination)

    assert scope.cancelled_caught
    assert candidates[0].settled and candidates[0].views[0].is_finished()
    assert root._subscriptions.staged is None
    assert root.generation == 0 and root.pending

    await root.send(delivered_to(message_harness()))

    assert root.generation == 2 and not root.pending


async def test_cancelling_refresh_preserves_live_state(monkeypatch: pytest.MonkeyPatch) -> None:
    panel = Counter()
    root = MessageRoot(panel, access=Everyone(), timeout=None)
    await root.send(delivered_to(message_harness()))
    live_view = root._presenter.publication.view
    live_plan = root.plan
    candidates = capture_draws(root, monkeypatch)
    panel.count = 1

    with anyio.CancelScope() as scope:

        async def cancel_delivery(*args: Any, **kwargs: Any) -> delivery.EditHandle | None:
            scope.cancel()
            await anyio.lowlevel.checkpoint()
            raise AssertionError("the edit should have been cancelled")

        with monkeypatch.context() as patch:
            patch.setattr(type(root._presenter.publication.first), "write", cancel_delivery)
            await root.refresh()

    assert scope.cancelled_caught
    assert candidates[0].settled and candidates[0].views[0].is_finished()
    assert root._presenter.publication.view is live_view and root.plan is live_plan
    assert live_view is not None and not live_view.is_finished()
    assert root.generation == 1 and root.pending
    assert root._subscriptions.staged is None

    assert await root.refresh() is PresentationStatus.WRITTEN
    assert root.generation == 3


async def renewal_root() -> MessageRoot:
    now = datetime.now(UTC)
    scheduler = MessageRootScheduler(clock=lambda: now)
    interaction = interaction_harness()
    interaction.expires_at = now + timedelta(seconds=30)
    root = MessageRoot(
        Counter(), access=Everyone(), scheduler=scheduler, timeout=None, expiry=RenewEphemeral(warning=60)
    )
    await root.send(delivered_to(message_harness(ephemeral=True), handle=delivery.handle_from(interaction)))
    assert root.handle is not None
    assert root._presenter.delivery.queue_expiry(now)
    return root


async def test_cancelling_renewal_discards_only_the_framework_view(monkeypatch: pytest.MonkeyPatch) -> None:
    root = await renewal_root()
    candidates = capture_renewals(root, monkeypatch)
    live_view = root._presenter.publication.view
    committed = dict(root.runtime.components)

    with anyio.CancelScope() as scope:

        async def cancel_delivery(*args: Any, **kwargs: Any) -> delivery.EditHandle | None:
            scope.cancel()
            await anyio.lowlevel.checkpoint()
            raise AssertionError("the renewal edit should have been cancelled")

        with monkeypatch.context() as patch:
            patch.setattr(type(root._presenter.publication.first), "write", cancel_delivery)
            await root.refresh()

    assert scope.cancelled_caught
    assert candidates[0].settled and candidates[0].views[0].is_finished()
    assert root._presenter.publication.view is live_view
    assert root.runtime.components == committed
    assert root.snapshot().lifecycle is MessageRootStatus.ACTIVE
    assert root.generation == 1 and root.pending


async def test_renewal_and_its_terminal_view_settle_without_application_commit(monkeypatch: pytest.MonkeyPatch) -> None:
    root = await renewal_root()
    candidates = capture_renewals(root, monkeypatch)
    applications: list[MessageRoot] = []
    root.on_committed(applications.append)

    assert await root.refresh() is PresentationStatus.WRITTEN

    renewed = candidates[0]
    assert renewed.settled and not renewed.views[0].is_finished()
    assert applications == []
    with pytest.raises(LayoutInvariantError, match="already settled"):
        root._presenter.publication.commit(
            renewed, _DeliveryReport(committable=True, written=frozenset({0}), interaction_written=False)
        )

    await root.finish()

    terminal = candidates[1]
    assert terminal.settled and terminal.views[0].is_finished()
    assert renewed.views[0].is_finished()
    assert applications == []


async def test_terminal_application_view_is_discarded_without_mounting_children(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mounts: list[str] = []

    class Child(Counter):
        @override
        def on_mount(self) -> None:
            mounts.append("child")

    class Parent(Component[ComponentsV2Target]):
        show_child: bool = state(False)

        def __init__(self) -> None:
            self.child = Child()

        @override
        def render(self) -> Any:
            return self.child.keyed("child") if self.show_child else Text("parent")

    parent = Parent()
    root = MessageRoot(parent, access=Everyone(), timeout=None)
    await root.send(delivered_to(message_harness()))
    candidates = capture_draws(root, monkeypatch)
    parent.show_child = True

    await root.finish()

    assert len(candidates) == 1
    assert candidates[0].settled and candidates[0].views[0].is_finished()
    assert mounts == []
    assert root._subscriptions.staged is None
    assert root.generation == 1


async def test_terminal_acknowledgement_error_does_not_settle_twice(monkeypatch: pytest.MonkeyPatch) -> None:
    root = MessageRoot(Counter(), access=Everyone(), timeout=None)
    await root.send(delivered_to(message_harness()))
    candidates = capture_draws(root, monkeypatch)
    failure = RuntimeError("acknowledgement failed")

    async def abandoned(*args: Any, **kwargs: Any) -> delivery.EditHandle | None:
        return None

    async def fail_acknowledgement(*args: Any, **kwargs: Any) -> None:
        raise failure

    monkeypatch.setattr(_Message, "write", abandoned)
    monkeypatch.setattr(message_delivery, "_acknowledge", fail_acknowledgement)

    with pytest.raises(ExceptionGroup) as caught:
        await root.finish_via(interaction_harness())

    assert caught.value.exceptions == (failure,)
    assert candidates[0].settled and candidates[0].views[0].is_finished()
    assert root._presenter.publication.view is None


async def test_controls_work_after_a_component_mount_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    failure = RuntimeError("mount failed")
    mounts: list[str] = []

    class FailingMount(Component[ComponentsV2Target]):
        count: int = state(0)

        @override
        def render(self) -> LayoutNode[ComponentsV2Target]:
            return build_actions(
                action(str(self.count), self.increment, key="increment"), key="counter", overflow="menu"
            )

        async def increment(self, event: PressEvent) -> None:
            self.count += 1

        @override
        def on_mount(self) -> None:
            mounts.append("mounted")
            raise failure

    panel = FailingMount()
    root = MessageRoot(panel, access=Everyone(), timeout=None)
    candidates = capture_draws(root, monkeypatch)

    with pytest.raises(ExceptionGroup) as caught:
        await root.send(delivered_to(message_harness()))

    assert caught.value.exceptions == (failure,)
    assert candidates[0].settled and not candidates[0].views[0].is_finished()
    assert root.runtime.components == {"$": panel}
    assert root._subscriptions.staged is None
    assert root.generation == candidates[0].generation
    assert root._presenter.publication.view is candidates[0].views[0]

    await root.dispatch("increment", interaction_harness(), generation=candidates[0].generation)

    assert panel.count == 1
    assert mounts == ["mounted"]
    assert root.generation == 2


@pytest.mark.parametrize("callback", ["_committed", "_presented"])
async def test_error_after_publication_keeps_the_delivered_generation(
    callback: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = MessageRoot(Counter(), access=Everyone(), timeout=None)
    candidates = capture_draws(root, monkeypatch)
    failure = RuntimeError("publication observer failed")

    def fail() -> None:
        raise failure

    monkeypatch.setattr(root._presenter.publication, callback, fail)

    with pytest.raises(RuntimeError) as caught:
        await root.send(delivered_to(message_harness()))

    assert caught.value is failure
    assert candidates[0].settled and not candidates[0].views[0].is_finished()
    assert root.generation == 1
    assert root._presenter.publication.view is candidates[0].views[0]
    assert root._subscriptions.staged is None


async def test_suppression_observer_error_does_not_roll_back_committed_state(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    root = MessageRoot(Counter(), access=Everyone(), timeout=None)
    await root.send(delivered_to(message_harness()))
    view = root._presenter.publication.view

    def fail() -> None:
        raise RuntimeError("suppression observer failed")

    monkeypatch.setattr(root._presenter.publication, "_committed", fail)

    with caplog.at_level("ERROR"):
        assert await root._presenter._present_async_update(through=None, source=0, profile=NOOP_OPERATION) is None

    assert "suppression observer failed" in caplog.text
    assert "already settled" not in caplog.text
    assert root._presenter.publication.view is view
    assert root._subscriptions.staged is None
    assert not root.pending


async def test_mount_invalidation_remains_pending_after_publication() -> None:
    class InvalidatingMount(Counter):
        @override
        def on_mount(self) -> None:
            self.count += 1

    root = MessageRoot(InvalidatingMount(), access=Everyone(), timeout=None)
    seen: list[tuple[int, bool]] = []
    observe: Callable[[MessageRoot], None] = lambda current: seen.append((current.generation, current.pending))
    root.on_committed(observe)

    await root.send(delivered_to(message_harness()))

    assert seen == [(1, True)]
    assert await root.refresh() is PresentationStatus.WRITTEN
    assert seen == [(1, True), (2, False)]
