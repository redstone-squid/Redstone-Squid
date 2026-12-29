"""Child results enter a fresh parent action after the child releases its lock."""

from collections.abc import Awaitable, Callable
from contextlib import suppress
from typing import override

import anyio
import pytest

from squid_reactivity import current_transaction, transaction
from squid_ui import ActionEventView, Component, DocumentLike, state
from squid_ui.ext.discord import CloseReason, Everyone, MessageRoot, Owner
from squid_ui.ext.discord.actions import ActionResponder
from squid_ui.ext.discord.primitives import Button, Row, Text
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import delivered_to, interaction_harness, message_harness, press_label, query
from squid_ui.interactions import ActionMiddleware, ActionProceed, ActionRequest
from squid_ui.routing import RouteRef


class Panel(Component[ComponentsV2Target]):
    value: int = state(0)

    def __init__(self, handler: Callable[[ActionEventView], Awaitable[None]] | None = None) -> None:
        self.handler = handler

    @override
    def render(self) -> DocumentLike[ComponentsV2Target]:
        return [Text(str(self.value)), Row((Button("Complete", self.complete, "complete"),))]

    async def complete(self, event: ActionEventView) -> None:
        if self.handler is not None:
            await self.handler(event)


async def test_result_uses_parent_transaction_after_child_unlock_and_preserves_message_authority() -> None:
    parent_panel = Panel()
    parent = MessageRoot(parent_panel, access=Everyone())
    await parent.send(delivered_to(message_harness(message_id=100)))
    parent_handle = parent._presenter.publication.first.handle
    child_transaction: object = None
    child_panel: Panel
    child: MessageRoot
    observed: list[bool] = []

    async def completed(event: ActionEventView) -> None:
        assert isinstance(event.responder, ActionResponder)
        assert event.responder.message_root is parent
        assert parent._actions.lock.locked()
        assert not child._actions.lock.locked()
        assert current_transaction() is not None
        assert current_transaction() is not child_transaction
        assert child_panel.value == 1
        parent_panel.value = 2

    async def finish(event: ActionEventView) -> None:
        nonlocal child_transaction
        child_transaction = current_transaction()
        child_panel.value = 1
        assert isinstance(event.responder, ActionResponder)
        responder = event.responder

        async def publish() -> None:
            assert current_transaction() is None
            observed.append(await parent._dispatch_screen_result(responder.interaction, completed))

        responder.on_success(publish)

    child_panel = Panel(finish)
    child = MessageRoot(child_panel, access=Everyone())
    await child.send(delivered_to(message_harness(message_id=200)))
    await press_label(child, "Complete", interaction_harness(message_id=200))
    assert observed == [True]
    assert parent_panel.value == 2
    assert parent._presenter.publication.first.handle is parent_handle
    assert not child._actions.lock.locked()
    await child.finish()
    await parent.finish()


async def test_callback_failure_is_reported_and_rolls_back_parent_state() -> None:
    panel = Panel()
    root = MessageRoot(panel, access=Everyone())
    await root.send(delivered_to(message_harness()))

    async def failed(_event: ActionEventView) -> None:
        panel.value = 10
        raise ValueError("cannot accept result")

    assert not await root._dispatch_screen_result(interaction_harness(), failed)
    assert panel.value == 0
    await root.finish()


@pytest.mark.parametrize("finished", [False, True])
async def test_parent_access_and_shutdown_reject_result(finished: bool) -> None:
    root = MessageRoot(Panel(), access=Owner(2) if not finished else Everyone())
    await root.send(delivered_to(message_harness()))
    if finished:
        await root.finish()

    async def unexpected(_event: ActionEventView) -> None:
        pytest.fail("result must not be accepted")

    assert not await root._dispatch_screen_result(interaction_harness(user_id=1), unexpected)
    await root.finish()


async def test_result_rejects_nested_child_transaction() -> None:
    root = MessageRoot(Panel(), access=Everyone())

    async def unexpected(_event: ActionEventView) -> None:
        pytest.fail("result must not enter a nested transaction")

    with transaction(), pytest.raises(RuntimeError, match="after the child action commits"):
        await root._dispatch_screen_result(interaction_harness(), unexpected)
    await root.finish()


@pytest.mark.parametrize("swallow", [False, True])
async def test_middleware_cannot_turn_missing_or_failed_callback_into_success(swallow: bool) -> None:
    class Middleware(ActionMiddleware):
        @override
        async def dispatch(self, request: ActionRequest, proceed: ActionProceed) -> None:
            if swallow:
                with suppress(ValueError):
                    await proceed()

    panel = Panel()
    root = MessageRoot(panel, access=Everyone(), middleware=(Middleware(),))
    await root.send(delivered_to(message_harness()))

    async def failed(_event: ActionEventView) -> None:
        panel.value = 10
        raise ValueError("cannot accept result")

    assert not await root._dispatch_screen_result(interaction_harness(), failed)
    assert panel.value == 0
    await root.finish()


async def test_parent_timeout_during_callback_rolls_back_without_deadlock() -> None:
    entered, release = anyio.Event(), anyio.Event()
    panel = Panel()
    root = MessageRoot(panel, access=Everyone())
    await root.send(delivered_to(message_harness()))
    accepted: list[bool] = []

    async def callback(_event: ActionEventView) -> None:
        panel.value = 10
        entered.set()
        await release.wait()

    async def dispatch() -> None:
        accepted.append(await root._dispatch_screen_result(interaction_harness(), callback))

    with anyio.fail_after(2):
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(dispatch)
            await entered.wait()
            await root.handle_timeout()
            release.set()
    assert accepted == [False]
    assert panel.value == 0
    assert root.close_reason is CloseReason.TIMEOUT


async def test_timeout_preserves_accepted_shutdown_reason() -> None:
    root = MessageRoot(Panel(), access=Everyone())
    await root.finish(reason=CloseReason.PARENT_CLOSED)
    await root.handle_timeout()
    assert root.close_reason is CloseReason.PARENT_CLOSED


@pytest.mark.parametrize("reason", [CloseReason.TIMEOUT, CloseReason.SHUTDOWN, CloseReason.CLOSED])
async def test_an_expired_message_offers_the_way_back(reason: CloseReason) -> None:
    root = MessageRoot(Panel(), access=Everyone())
    root.resume_at = lambda: RouteRef("ui:/place", "ui>/place")
    message = message_harness()
    await root.send(delivered_to(message))
    await root.finish(reason=reason)
    view = message.edit.await_args.kwargs["view"]
    assert query(view, 'Button[label="Complete"][disabled=true]').exists()
    assert query(view, 'Button[custom_id="ui>/place"][disabled=false]').exists() is reason.expired
