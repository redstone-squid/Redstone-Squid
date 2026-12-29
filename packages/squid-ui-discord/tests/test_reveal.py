"""Reveal commands belong to action commit and successful delivery."""

from typing import override

import anyio
import pytest

import squid_ui as ui
from squid_reactivity import transaction
from squid_reactivity.transactions import readonly_transaction
from squid_ui.ext.discord import Everyone, MessageRoot, testing
from squid_ui.ext.discord.messages.reconciliation import _MessageReconciliation
from squid_ui.ext.discord.testing import StagedUI, stage
from squid_ui.interactions import Actor, PressEvent
from squid_ui.interactions.scope import InteractionScope
from squid_ui.paths import ROOT
from squid_ui.runtime import ComponentRuntime
from squid_ui.testing import RecordingResponder


class Rows(ui.Component):
    rows = ui.ref()

    async def _noop(self, event: ui.PressEvent) -> None:
        await event.acknowledge()

    async def _reveal(self, event: ui.PressEvent) -> None:
        event.reveal(self.rows, "actions-2")

    @override
    def render(self) -> ui.LayoutNode:
        return ui.stack(
            ui.actions(ui.action("Reveal last", self._reveal, key="reveal"), key="persistent", overflow="menu"),
            ui.paginated(
                *(
                    ui.actions(
                        ui.action(str(i), self._noop, key=f"row-{i}"),
                        key=f"actions-{i}",
                        overflow="menu",
                    ).unbreakable()
                    for i in range(3)
                ),
                key="rows",
                title="",
                ref=self.rows,
                page_size=1,
            ),
        )


def _open_rows(staged: StagedUI) -> list[str | None]:
    return [control.name for control in staged.controls() if control.name in {"0", "1", "2"}]


async def test_same_target_can_be_revealed_again_without_sticking_to_later_renders() -> None:
    async with stage(Rows()) as staged:
        assert staged.is_visible("0")
        await staged.press("Reveal last")
        assert staged.is_visible("2")
        assert not staged.root.presentation.pending_reveals
        await staged.press(selector='Button[label="Previous"]')
        await staged.press(selector='Button[label="Previous"]')
        assert staged.is_visible("0")
        await staged.root.refresh()
        assert staged.is_visible("0")
        await staged.press("Reveal last")
        assert staged.is_visible("2")


async def test_failed_delivery_preserves_the_request_and_old_cursor(monkeypatch: pytest.MonkeyPatch) -> None:
    async with stage(Rows()) as staged:
        old = staged.root.presentation.cursor("$/rows")
        with monkeypatch.context() as patch:

            async def fail(*args: object, **kwargs: object) -> None:
                raise RuntimeError("delivery failed")

            patch.setattr(_MessageReconciliation, "update", fail)
            with pytest.raises(RuntimeError, match="delivery failed"):
                await staged.press("Reveal last")
        assert staged.root.presentation.cursor("$/rows") == old
        assert staged.root.presentation.pending_reveals
        assert staged.is_visible("0")
        await staged.root.refresh()
        assert staged.is_visible("2")
        assert not staged.root.presentation.pending_reveals


@pytest.mark.parametrize("cancel", [False, True])
async def test_rollback_discards_reveal_commands(cancel: bool) -> None:
    runtime = ComponentRuntime(Rows())
    runtime.commit(runtime.prepare())
    scope = InteractionScope.at(ROOT, runtime.placements.selected)

    async def fail(event: ui.PressEvent) -> None:
        event.reveal(ui.ref())
        if cancel:
            raise anyio.get_cancelled_exc_class()()
        raise ValueError("action failed")

    error = anyio.get_cancelled_exc_class() if cancel else ValueError
    with pytest.raises(error), transaction() as tx:
        await scope.invoke(fail, PressEvent(Actor("reader"), RecordingResponder(), context=object(), _transaction=tx))
    assert not runtime.presentation.pending_reveals
    runtime.finish()


async def test_shared_instance_reveal_is_scoped_to_the_pressed_placement() -> None:
    def target() -> int:
        return 2

    presses: list[ui.PressEvent] = []

    class ScopedRows(Rows):
        @override
        async def _reveal(self, event: ui.PressEvent) -> None:
            presses.append(event)
            event.reveal(self.rows, f"actions-{event.use(target)}")

    class Screen(ui.Component):
        @override
        def setup(self) -> None:
            self.install(target)
            self.rows = ScopedRows()

        @override
        def render(self) -> ui.LayoutNode:
            return ui.stack(self.rows.keyed("left"), self.rows.keyed("right"))

    async with stage(Screen()) as staged:
        await staged.press(next(control for control in staged.controls() if control.name == "Reveal last"))
        assert _open_rows(staged) == ["2", "0"]
        with pytest.raises(RuntimeError, match="active presentation interaction"):
            presses[0].use(target)
        assert not staged.root.presentation.pending_reveals


async def test_older_candidate_does_not_consume_a_newer_request_for_the_same_target() -> None:
    rows = Rows()
    root = MessageRoot(rows, access=Everyone(), timeout=None)
    message = testing.message_harness()
    await root.send(testing.delivered_to(message))
    scope = root.runtime.placements.selected.get(ROOT)
    assert scope is not None
    reference = (rows.rows, "actions-2")
    root.presentation.request_reveal(scope, reference)
    candidate = root._presenter.stage()
    root.presentation.request_reveal(scope, reference)
    latest = tuple(root.presentation.pending_reveals.values())
    root.presentation.apply_updates(candidate.planned.session_updates)
    assert tuple(root.presentation.pending_reveals.values()) == latest
    root._presenter.publication.discard(candidate)
    await root.finish()


async def test_latest_commands_win_per_region_and_independent_regions_move_together() -> None:
    class Pair(Rows):
        @override
        async def _reveal(self, event: ui.PressEvent) -> None:
            event.reveal(self.rows, "left", "actions-2")
            event.reveal(self.rows, "right", "actions-1")
            event.reveal(self.rows, "left", "actions-0")

        @override
        def render(self) -> ui.LayoutNode:
            return ui.stack(
                ui.actions(ui.action("Reveal", self._reveal, key="reveal"), key="persistent", overflow="menu"),
                *(
                    ui.paginated(
                        *(
                            ui.actions(
                                ui.action(str(i), self._noop, key=f"{name}-{i}"),
                                key=f"actions-{i}",
                                overflow="menu",
                            ).unbreakable()
                            for i in range(3)
                        ),
                        key=name,
                        title="",
                        page_size=1,
                    )
                    for name in ("left", "right")
                ),
                ref=self.rows,
            )

    async with stage(Pair()) as staged:
        await staged.press("Reveal")
        assert _open_rows(staged) == ["0", "1"]
        assert not staged.root.presentation.pending_reveals
        await staged.root.refresh()
        assert _open_rows(staged) == ["0", "1"]


async def test_reveal_selects_both_nested_region_coordinates() -> None:
    class Nested(Rows):
        @override
        async def _reveal(self, event: ui.PressEvent) -> None:
            event.reveal(self.rows, "inner", "actions-2")

        @override
        def render(self) -> ui.LayoutNode:
            return ui.stack(
                ui.actions(ui.action("Reveal", self._reveal, key="reveal"), key="persistent", overflow="menu"),
                ui.paginated(
                    ui.paragraph("Introduction").unbreakable(),
                    ui.paginated(
                        *(
                            ui.actions(
                                ui.action(str(i), self._noop, key=f"row-{i}"),
                                key=f"actions-{i}",
                                overflow="menu",
                            ).unbreakable()
                            for i in range(3)
                        ),
                        key="inner",
                        title="",
                        page_size=1,
                    ),
                    key="outer",
                    ref=self.rows,
                    title="",
                    page_size=1,
                ),
            )

    async with stage(Nested()) as staged:
        assert "Introduction" in staged.texts()
        await staged.press("Reveal")
        assert staged.is_visible("2")
        assert "Introduction" not in staged.texts()
        assert not staged.root.presentation.pending_reveals


async def test_later_page_turn_supersedes_a_failed_reveal(monkeypatch: pytest.MonkeyPatch) -> None:
    async with stage(Rows()) as staged:
        with monkeypatch.context() as patch:

            async def fail(*args: object, **kwargs: object) -> None:
                raise RuntimeError("delivery failed")

            patch.setattr(_MessageReconciliation, "update", fail)
            with pytest.raises(RuntimeError, match="delivery failed"):
                await staged.press("Reveal last")
        await staged.press(selector='Button[label="Next"]')
        assert staged.is_visible("1")
        assert not staged.root.presentation.pending_reveals
        await staged.root.refresh()
        assert staged.is_visible("1")


async def test_absent_target_is_a_one_shot_noop() -> None:
    class Missing(Rows):
        @override
        async def _reveal(self, event: ui.PressEvent) -> None:
            event.reveal(self.rows, "absent")

    async with stage(Missing()) as staged:
        await staged.press("Reveal last")
        assert staged.is_visible("0")
        assert not staged.root.presentation.pending_reveals


async def test_reveal_can_certify_a_partial_destination() -> None:
    class Partial(Rows):
        @override
        async def _reveal(self, event: ui.PressEvent) -> None:
            event.reveal(self.rows, "last")

        @override
        def render(self) -> ui.LayoutNode:
            return ui.stack(
                ui.actions(ui.action("Reveal", self._reveal, key="reveal"), key="persistent", overflow="menu"),
                ui.bullets(
                    ui.bullet("a" * 2100, key="first"),
                    ui.bullet("b" * 5000, key="middle"),
                    ui.bullet("c" * 2100, key="last"),
                    key="items",
                    ref=self.rows,
                    group_size=1,
                ),
            )

    async with stage(Partial()) as staged:
        assert staged.has_text("a" * 2100)
        await staged.press("Reveal")
        assert staged.has_text("c" * 2100)
        assert not staged.root.presentation.pending_reveals
        assert staged.root.plan is not None
        assert all(pager.pages is None for pager in staged.root.plan.scene.pagers)


async def test_readonly_action_cannot_queue_a_reveal() -> None:
    rows = Rows()
    runtime = ComponentRuntime(rows)
    runtime.commit(runtime.prepare())
    scope = InteractionScope.at(ROOT, runtime.placements.selected)
    with readonly_transaction() as tx:
        event = PressEvent(Actor("reader"), RecordingResponder(), context=object(), _transaction=tx)
        with pytest.raises(RuntimeError, match="read-only actions"):
            await scope.invoke(rows._reveal, event)
    assert not runtime.presentation.pending_reveals
    runtime.finish()
