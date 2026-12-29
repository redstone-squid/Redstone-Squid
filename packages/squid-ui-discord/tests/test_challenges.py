"""Guard challenges ask the actor before admitting an action.

Approval resumes the original action through its guards again, with a fresh UI transaction.
The dialog must leave the original message root free to handle other interactions while waiting.
"""

from typing import Any, override

import anyio

import squid_ui as ui
import squid_ui_widgets as widgets
from squid_ui import ActionEvent, Component, state
from squid_ui.ext.discord import Everyone, MessageRoot
from squid_ui.ext.discord.challenges import ChallengeRunner
from squid_ui.ext.discord.messages.contracts import ChallengeRequest
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import commit_render, interaction_harness, press_label
from squid_ui.interactions import ActionMode


class _Panel(Component[ComponentsV2Target]):
    """One guarded action that counts the presses it was actually allowed to run."""

    count: int = state(0)
    edits = ui.history()

    def __init__(self, *, guard: ui.guards.Guard, mode: ActionMode = ActionMode.EXCLUSIVE) -> None:
        self.guard = guard
        self.mode = mode

    @override
    def render(self):
        go = ui.command(self.go, guard=self.guard, mode=self.mode, record=ui.Recording(self.edits, "Increment"))
        return ui.actions(
            ui.action("Go", go, key="go"),
            key="panel",
            overflow="menu_first" if self.mode is ActionMode.REBASE else "menu",
        )

    async def go(self, event: ActionEvent) -> None:
        assert isinstance(event, ui.PressEvent)
        self.count += 1


class _Recorder:
    """A presenter that keeps the request instead of showing anything."""

    def __init__(self) -> None:
        self.requests: list[ChallengeRequest] = []

    async def present(self, request: ChallengeRequest) -> None:
        self.requests.append(request)

    @property
    def only(self) -> ChallengeRequest:
        assert len(self.requests) == 1, f"expected one challenge, got {len(self.requests)}"
        return self.requests[0]


def _panel(guard: ui.guards.Guard, **kwargs: Any) -> tuple[_Panel, MessageRoot, _Recorder]:
    presenter = _Recorder()
    panel = _Panel(guard=guard, **kwargs)
    message_root = MessageRoot(panel, access=Everyone(), timeout=None, challenge=presenter)
    commit_render(message_root)
    return panel, message_root, presenter


class TestIssuing:
    async def test_a_challenge_admits_nothing_and_leaves_the_panel_free(self):
        panel, message_root, presenter = _panel(widgets.guards.confirm("Delete everything?"))
        generation = message_root.generation

        await press_label(message_root, "Go", interaction_harness())

        assert panel.count == 0
        assert message_root.generation == generation
        assert not message_root._actions.lock.locked(), "the dialog must not hold the panel's dispatch lock"
        assert presenter.only.key == "go"


class TestResuming:
    async def test_approval_runs_the_press_the_actor_confirmed(self):
        panel, message_root, presenter = _panel(widgets.guards.confirm("Sure?"), mode=ActionMode.REBASE)
        (menu,) = message_root._presenter.publication.handlers
        await message_root.dispatch(menu, interaction_harness(), ["go"])
        assert not panel.edits.can_undo

        await presenter.only.approve()

        assert panel.count == 1
        assert panel.edits.undo_label == "Increment"

    async def test_approval_admits_exactly_one_press(self):
        panel, message_root, presenter = _panel(widgets.guards.confirm("Sure?"))
        await press_label(message_root, "Go", interaction_harness())
        request = presenter.only

        await request.approve()
        await request.approve()

        # Two approvals are two presses, and each spends its own: what must not happen is one
        # approval admitting a later, unasked press.
        assert panel.count == 2
        await press_label(message_root, "Go", interaction_harness())
        assert panel.count == 2

    async def test_a_challenge_answered_by_the_wrong_actor_admits_nothing(self):
        panel, message_root, presenter = _panel(widgets.guards.confirm("Sure?"))
        await press_label(message_root, "Go", interaction_harness(user_id=11))

        await presenter.only.approve()
        await press_label(message_root, "Go", interaction_harness(user_id=22))

        assert panel.count == 1
        assert len(presenter.requests) == 2


class TestDeclining:
    async def test_a_decline_runs_nothing_and_leaves_no_approval_behind(self):
        panel, message_root, presenter = _panel(widgets.guards.confirm("Sure?"))
        await press_label(message_root, "Go", interaction_harness())

        await presenter.only.decline()
        await press_label(message_root, "Go", interaction_harness())

        assert panel.count == 0
        assert len(presenter.requests) == 2, "the next press asks again"


class TestRunner:
    async def test_concurrency_bounds_how_many_approved_presses_run_at_once(self):
        runner = ChallengeRunner(concurrency=2)
        release = anyio.Event()
        started = anyio.Event()
        peak = 0
        finished: list[int] = []

        async def press(index: int) -> None:
            nonlocal peak
            peak = max(peak, runner.active_count)
            if runner.active_count == 2:
                started.set()
            await release.wait()
            finished.append(index)

        async with anyio.create_task_group() as tasks:
            tasks.start_soon(runner.run)
            await anyio.sleep(0)
            for index in range(4):
                runner.resume(lambda index=index: press(index))
            with anyio.fail_after(2):
                await started.wait()
            await anyio.sleep(0)

            assert peak == 2, "the runner started more presses than its concurrency bound"

            release.set()
            with anyio.fail_after(2):
                while len(finished) < 4:
                    await anyio.sleep(0)
            tasks.cancel_scope.cancel()

        assert sorted(finished) == [0, 1, 2, 3]
        assert runner.active_count == 0
