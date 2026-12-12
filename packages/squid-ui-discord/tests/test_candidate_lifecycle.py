"""Candidates settle across delivery, cancellation, and terminal view lifetimes."""

from typing import Any, override

import anyio
import pytest

from squid_ui import Component, state
from squid_ui.errors import LayoutInvariantError
from squid_ui.ext.discord import Everyone, MessageRoot, delivery
from squid_ui.ext.discord.messages.candidates import _Candidate, _PlannedRender
from squid_ui.ext.discord.messages.payload import MessagePayload
from squid_ui.ext.discord.primitives import Text
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import delivered_to, message_harness
from squid_ui.profiling import PresentationStatus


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
