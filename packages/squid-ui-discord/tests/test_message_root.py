"""Keep a reactive component tree and its Discord message in sync.

MessageRoot stages renders before delivery and keeps the active handlers aligned with
the visible controls. These tests cover failed writes, interaction dispatch, resource
loading, and shutdown, using recorded Discord calls instead of network requests.
"""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any, override

import anyio
import discord
import pytest

import squid_ui as ui
import squid_ui.ext.discord
import squid_ui.ext.discord.messages.contracts
from squid_i18n import tr
from squid_reactivity import ReactiveWriteError
from squid_reactivity.resources import Failed, Pending, PendingMode, Ready
from squid_ui import (
    ActionEvent,
    Component,
    Document,
    LayoutNode,
    PressEvent,
    SelectionEvent,
    resource,
    state,
)
from squid_ui import form_trigger as sl_form
from squid_ui.authoring.semantic import Paragraph
from squid_ui.chrome import Chrome
from squid_ui.content.assets import Asset, InlineAsset
from squid_ui.content.text import Localization
from squid_ui.ext.discord import Everyone, MessageRoot, Owner, RenewEphemeral, delivery, testing
from squid_ui.ext.discord.messages.contracts import MessageRootStatus
from squid_ui.ext.discord.messages.scheduler import MessageRootScheduler
from squid_ui.ext.discord.primitives import (
    Button,
    Heading,
    Lines,
    Option,
    Row,
    SelectMenu,
    Text,
)
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import (
    AsyncCallRecorder,
    commit_render,
    delivered_to,
    interaction_harness,
    message_harness,
    press_label,
)
from squid_ui.interactions import ActionMiddleware, ActionMode, ActionProceed, ActionRequest
from squid_ui.interactions.forms import FormSpec, TextField
from squid_ui.profiling import (
    MemoryProfiler,
    OperationKind,
    PresentationStatus,
    RuntimeTrace,
)


class Counter(Component[ComponentsV2Target]):
    count: int = state(0)

    @override
    def render(self):
        return [
            Heading("Counter"),
            Text(f"count: {self.count}"),
            Row((Button(label="+1", on_click=self.increment, key="inc"),)),
        ]

    async def increment(self, event: PressEvent) -> None:
        self.count += 1


async def _armed_root(
    component: Component[Any, Any] | None = None,
    *,
    access: squid_ui.ext.discord.AccessPolicy | None = None,
    on_error: squid_ui.ext.discord.messages.contracts.ErrorHook | None = None,
) -> tuple[MessageRoot, Any, MessageRootScheduler]:
    """Deliver an ephemeral root with a token inside its warning window and arm renewal."""
    now = datetime.now(UTC)
    scheduler = MessageRootScheduler(clock=lambda: now)
    interaction = interaction_harness()
    interaction.expires_at = now + timedelta(seconds=30)
    message_root = MessageRoot(
        Counter() if component is None else component,
        access=Everyone() if access is None else access,
        scheduler=scheduler,
        timeout=None,
        expiry=RenewEphemeral(warning=60),
        on_error=on_error,
    )
    await message_root.send(delivered_to(message_harness(ephemeral=True), handle=delivery.handle_from(interaction)))
    assert message_root.handle is not None
    assert message_root._presenter.delivery.queue_expiry(now)
    await message_root.refresh()
    return message_root, interaction, scheduler


class TestEphemeralRenewal:
    async def test_renewal_restores_latest_state_on_the_same_message(self) -> None:
        component = Counter()
        message_root, _, _ = await _armed_root(component)
        component.count = 7
        generation = message_root.generation
        interaction = interaction_harness(message_id=99)

        await press_label(message_root, "Continue Session", interaction, generation=generation)

        payload = str(interaction.response.edit_message.await_args.kwargs["view"].to_components())
        assert "count: 7" in payload
        assert message_root.snapshot().lifecycle is MessageRootStatus.ACTIVE
        assert message_root.handle is not None and message_root.handle.expires_at == interaction.expires_at
        assert not message_root.pending

    async def test_denied_renewal_keeps_the_screen_and_old_authority(self) -> None:
        message_root, _, _ = await _armed_root(access=Owner(1))
        original = message_root.handle
        interaction = interaction_harness(user_id=2)

        await press_label(message_root, "Continue Session", interaction, generation=message_root.generation)

        interaction.response.send_message.assert_awaited_once()
        assert message_root.handle is original
        assert message_root.snapshot().lifecycle is MessageRootStatus.RENEWAL_ARMED


class Child(Component[ComponentsV2Target]):
    def __init__(self, mounted: list[str]) -> None:
        self.mounted = mounted

    @override
    def render(self):
        return Text("child")

    @override
    def on_mount(self) -> None:
        self.mounted.append("child")


class Panel(Component[ComponentsV2Target]):
    """A pager, a button and an optional child — one of each thing a commit publishes."""

    entries: tuple[str, ...] = state(factory=lambda: tuple(f"entry {index}" for index in range(6)))
    show_child: bool = state(False)

    def __init__(self, mounted: list[str]) -> None:
        self.child = Child(mounted)

    @override
    def render(self):
        nodes: list[LayoutNode[ComponentsV2Target]] = [
            Lines(self.entries).paged(key="entries", page_size=2),
            Row((Button("add", self.add, "add"),)),
        ]
        if self.show_child:
            nodes.append(self.child.keyed("child"))
        return nodes

    async def add(self, event: PressEvent) -> None:
        self.entries = (*self.entries, "added")
        self.show_child = True


class _RefusingHandle:
    """An edit handle Discord rejects for a reason that is not staleness."""

    permanent = False
    expires_at: datetime | None = None
    mode = squid_ui.ext.discord.MessageMode.COMPONENTS_V2

    def expired(self) -> bool:
        return False

    async def write(self, *args: Any, **kwargs: Any) -> None:
        raise testing.http_error(message="edit refused")


def _refuse_handle(*args: Any, **kwargs: Any) -> _RefusingHandle:
    return _RefusingHandle()


def _button(view: discord.ui.LayoutView) -> discord.ui.Button:
    return next(item for item in view.walk_children() if isinstance(item, discord.ui.Button))


def _operation_trace(profiler: MemoryProfiler, operation: OperationKind) -> RuntimeTrace:
    snapshot = profiler.snapshot()
    traces = (*snapshot.recent, *snapshot.slow, *snapshot.failed, *snapshot.deadline_misses)
    matches = {trace.trace_id: trace for trace in traces if trace.operation is operation}
    assert len(matches) == 1
    return next(iter(matches.values()))


class TestRenderAndWire:
    async def test_click_mutates_state_and_edits(self):
        component = Counter()
        message_root = MessageRoot(component, access=Everyone(), timeout=None)
        commit_render(message_root)
        interaction = interaction_harness()

        await press_label(message_root, "+1", interaction)

        assert component.count == 1
        edited_view = interaction.response.edit_message.await_args.kwargs["view"]
        texts = [i.content for i in edited_view.walk_children() if isinstance(i, discord.ui.TextDisplay)]
        assert "count: 1" in texts

    def test_localize_retranslates_content_chrome_and_runtime_context(self):
        class Localized(Component[ComponentsV2Target]):
            @override
            def render(self):
                greeting = tr(t"test-hello = Hello")
                return [
                    Paragraph(greeting),
                    Paragraph(f"Eager: {greeting.resolve()}"),
                    Lines(("a", "b")).paged(key="lines", page_size=1),
                ]

        chrome = Chrome(previous=tr(t"test-previous = Previous"), next=tr(t"test-next = Next"))
        message_root = MessageRoot(
            Localized(), access=Everyone(), chrome=chrome, localization=Localization("en"), timeout=None
        )
        commit_render(message_root)

        localization = Localization("fr", ("test-hello = Bonjour\ntest-previous = Précédent\ntest-next = Suivant",))
        message_root.localize(localization)
        view = commit_render(message_root)

        texts = [item.content for item in view.walk_children() if isinstance(item, discord.ui.TextDisplay)]
        labels = [item.label for item in view.walk_children() if isinstance(item, discord.ui.Button)]
        assert texts[:2] == ["Bonjour", "Eager: Bonjour"]
        assert labels == ["Précédent", "1 / 2", "Suivant"]
        assert message_root.runtime.context[ui.chrome.localization] is localization

    async def test_stale_key_is_acknowledged_not_crashed(self):
        message_root = MessageRoot(Counter(), access=Everyone(), timeout=None)
        commit_render(message_root)
        interaction = interaction_harness()

        await message_root.dispatch("gone", interaction)

        interaction.response.defer.assert_awaited_once()

    async def test_slow_handler_is_acknowledged_by_the_runtime_watchdog(self):
        started = anyio.Event()
        release = anyio.Event()

        class Slow(Component[ComponentsV2Target]):
            @override
            def render(self):
                return Row((Button("slow", self.slow, "slow"),))

            async def slow(self, event: PressEvent) -> None:
                started.set()
                await release.wait()

        message_root = MessageRoot(Slow(), access=Everyone(), timeout=None, discord_latency=2.99)
        commit_render(message_root)
        interaction = interaction_harness()

        async def dispatch() -> None:
            await press_label(message_root, "slow", interaction)

        async with anyio.create_task_group() as tasks:
            tasks.start_soon(dispatch)
            await started.wait()
            await anyio.sleep(0.02)
            interaction.response.defer.assert_awaited_once()
            interaction.response._done = True
            release.set()


class TestAccessPolicy:
    async def test_wrong_user_is_rejected_ephemerally(self):
        now = 0.0
        component = Counter()
        message_root = MessageRoot(component, access=Owner(42), timeout=30, clock=lambda: now)
        commit_render(message_root)
        now = 10.0
        interaction = interaction_harness(user_id=99)

        await press_label(message_root, "+1", interaction)

        assert component.count == 0
        assert message_root.snapshot().idle == 10
        send = interaction.response.send_message
        assert send.await_args.kwargs["ephemeral"] is True

    async def test_modal_submissions_pass_through_the_same_policy(self) -> None:
        submitted = AsyncCallRecorder()
        spec = FormSpec("Rename", (TextField(key="name", label="Name"),))
        message_root = MessageRoot(Counter(), access=Owner(42), timeout=None)
        interaction = interaction_harness(user_id=99)

        await message_root.dispatch_submit("rename", interaction, spec, {"name": "Ada"}, submitted)

        submitted.assert_not_awaited()
        assert interaction.response.send_message.await_args.kwargs["ephemeral"] is True


class TestFinishHooks:
    async def test_a_hook_fires_once_across_repeated_finishes(self):
        message_root = MessageRoot(Counter(), access=Everyone(), timeout=None)
        seen: list[MessageRoot] = []
        message_root.on_finish(lambda finished: _record(seen, finished))

        await message_root.finish(disable=False)
        await message_root.finish(disable=False)
        await message_root.handle_timeout()

        assert seen == [message_root]

    async def test_a_late_click_never_reaches_the_handler(self):
        """`view.stop()` hides this in production; a superseded-but-visible message does not."""
        component = Counter()
        message_root = MessageRoot(component, access=Everyone(), timeout=None)
        commit_render(message_root)
        await message_root.finish(disable=False)
        interaction = interaction_harness()

        await message_root.dispatch("inc", interaction)

        assert component.count == 0
        assert interaction.response.send_message.await_args.kwargs["ephemeral"] is True


async def _record(seen: list[MessageRoot], message_root: MessageRoot) -> None:
    seen.append(message_root)


class TestActionPolicy:
    async def test_exclusive_action_from_a_stale_view_is_acknowledged_without_running(self):
        component = Counter()
        message_root = MessageRoot(component, access=Everyone(), timeout=None)
        commit_render(message_root)
        stale_generation = message_root.generation
        commit_render(message_root)
        interaction = interaction_harness()

        await press_label(message_root, "+1", interaction, generation=stale_generation)

        assert component.count == 0
        interaction.response.defer.assert_awaited_once()

    async def test_rebase_action_uses_the_handler_from_the_current_generation(self):
        calls: list[str] = []

        class Rebased(Component[ComponentsV2Target]):
            current = False

            @override
            def render(self):
                handler = self.new if self.current else self.old
                return Row((Button("run", handler, "run", mode=ActionMode.REBASE),))

            async def old(self, event: PressEvent) -> None:
                calls.append("old")

            async def new(self, event: PressEvent) -> None:
                calls.append("new")

        component = Rebased()
        message_root = MessageRoot(component, access=Everyone(), timeout=None)
        commit_render(message_root)
        stale_generation = message_root.generation
        component.current = True
        commit_render(message_root)

        await press_label(message_root, "run", interaction_harness(), generation=stale_generation)

        assert calls == ["new"]

    async def test_exclusive_submit_still_rejects_a_stale_generation(self):
        calls: list[str] = []
        spec = FormSpec("Rename", (TextField(key="name", label="Name"),))

        async def submit(event) -> None:
            calls.append("submit")

        message_root = MessageRoot(Counter(), access=Everyone(), timeout=None)
        commit_render(message_root)
        stale = message_root.generation
        commit_render(message_root)
        interaction = interaction_harness()

        await message_root.dispatch_submit("rename", interaction, spec, {"name": "Ada"}, submit, generation=stale)

        assert calls == []
        interaction.response.defer.assert_awaited_once()

    async def test_parallel_read_rolls_back_and_reports_state_writes(self):
        class Reader(Component[ComponentsV2Target]):
            count: int = state(0)

            @override
            def render(self):
                return Row((Button("read", self.read, "read", mode=ActionMode.PARALLEL_READ),))

            async def read(self, event: PressEvent) -> None:
                self.count += 1

        component = Reader()
        hook = AsyncCallRecorder()
        message_root = MessageRoot(component, access=Everyone(), timeout=None, on_error=hook)
        commit_render(message_root)

        await press_label(message_root, "read", interaction_harness())

        assert component.count == 0
        assert hook.await_args is not None
        assert isinstance(hook.await_args.args[1], ReactiveWriteError)


class TestActionMiddleware:
    async def test_short_circuit_skips_the_handler_and_still_acknowledges(self) -> None:
        class Stop(ActionMiddleware):
            @override
            async def dispatch(self, request: ActionRequest, proceed: ActionProceed) -> None: ...

        component = Counter()
        message_root = MessageRoot(component, access=Everyone(), middleware=(Stop(),), timeout=None)
        commit_render(message_root)
        interaction = interaction_harness()

        await press_label(message_root, "+1", interaction)

        assert component.count == 0
        interaction.response.defer.assert_awaited_once_with()


class TestErrors:
    async def test_failed_handler_rolls_back_all_state_changes(self):
        class Boom(Component[ComponentsV2Target]):
            count: int = state(0)
            entries: tuple[str, ...] = state(())

            @override
            def render(self):
                return [Row((Button(label="x", on_click=self.explode, key="x"),))]

            async def explode(self, interaction) -> None:
                self.count = 1
                self.entries = ("partial",)
                message = "boom"
                raise RuntimeError(message)

        component = Boom()
        hook = AsyncCallRecorder()
        message_root = MessageRoot(component, access=Everyone(), timeout=None, on_error=hook)
        commit_render(message_root)

        await press_label(message_root, "x", interaction_harness())

        assert component.count == 0
        assert component.entries == ()
        assert not message_root.pending


class TestSelect:
    async def test_select_handler_receives_values(self):
        picked: list[str] = []

        class Picker(Component[ComponentsV2Target]):
            @override
            def render(self):
                return [
                    SelectMenu(
                        options=(Option("A", "a"), Option("B", "b")),
                        on_select=self.pick,
                        key="pick",
                    )
                ]

            async def pick(self, event: SelectionEvent) -> None:
                picked.extend(event.values)

        message_root = MessageRoot(Picker(), access=Everyone(), timeout=None)
        view = commit_render(message_root)
        assert any(isinstance(item, discord.ui.Select) for item in view.walk_children())

        await message_root.dispatch("pick", interaction_harness(), ["b"])

        assert picked == ["b"]


class TestLifecycle:
    async def test_finish_disables_controls(self):
        message_root = MessageRoot(Counter(), access=Everyone(), timeout=None)
        message: Any = message_harness()
        await message_root.send(delivered_to(message))

        await message_root.finish()

        disabled_view = message.edit.await_args.kwargs["view"]
        assert _button(disabled_view).disabled
        interaction = interaction_harness()
        await message_root.dispatch("inc", interaction)  # finished message roots ignore late clicks
        interaction.response.edit_message.assert_not_awaited()


class TestDeliveryAtomicity:
    """Failed writes must not publish a candidate's handlers or component lifecycle."""

    async def test_failed_edit_keeps_the_visible_generation_live(self, monkeypatch):
        mounted: list[str] = []
        panel = Panel(mounted)
        message_root = MessageRoot(panel, access=Everyone(), timeout=None)
        commit_render(message_root)
        await press_label(message_root, "Next", interaction_harness())
        assert message_root.presentation.cursor("entries").position.page == 1

        live_generation = message_root.generation
        # Compare mapping identity: snapshot handler keys would miss a premature replacement.
        live_handlers = message_root._presenter.publication.handlers
        panel.entries = (*panel.entries, "entry 6")  # a new fingerprint: the staged render resets the cursor
        panel.show_child = True  # a component the failed generation must not mount

        monkeypatch.setattr(delivery, "handle_from", _refuse_handle)
        with pytest.raises(discord.HTTPException):
            await message_root.refresh(interaction_harness())

        assert message_root.generation == live_generation
        assert message_root._presenter.publication.handlers is live_handlers
        assert message_root.pending
        assert mounted == []
        assert message_root.presentation.cursor("entries").position.page == 1
        # Discarded planning updates must leave strategy state unchanged along with cursors.

    async def test_concurrent_immediate_actions_serialize_delivery(self):
        started = asyncio.Event()
        release = asyncio.Event()
        active = 0
        maximum_active = 0
        entered = 0

        class ImmediatePanel(Component[ComponentsV2Target]):
            count: int = state(0)

            @override
            def render(self):
                return Row(
                    (
                        Button(f"a:{self.count}", self.click, "a", mode=ActionMode.IMMEDIATE),
                        Button(f"b:{self.count}", self.click, "b", mode=ActionMode.IMMEDIATE),
                    )
                )

            async def click(self, event: PressEvent) -> None:
                nonlocal entered
                entered += 1
                if entered == 2:
                    started.set()
                await release.wait()
                self.count += 1

        component = ImmediatePanel()
        message_root = MessageRoot(component, access=Everyone(), timeout=None)
        message: Any = message_harness()
        await message_root.send(delivered_to(message))

        async def edit(*args: Any, **kwargs: Any) -> Any:
            nonlocal active, maximum_active
            active += 1
            maximum_active = max(maximum_active, active)
            await anyio.sleep(0)
            active -= 1
            return message

        first = interaction_harness()
        second = interaction_harness()
        first.response.edit_message.callback = edit
        second.response.edit_message.callback = edit

        async def dispatch_first() -> None:
            await press_label(message_root, "a:0", first)

        async def dispatch_second() -> None:
            await press_label(message_root, "b:0", second)

        async with anyio.create_task_group() as tasks:
            tasks.start_soon(dispatch_first)
            tasks.start_soon(dispatch_second)
            await started.wait()
            release.set()

        assert component.count == 2
        assert maximum_active == 1
        assert not message_root.pending


class _Destination:
    """Record the delivered payload and return the configured message and edit handle."""

    def __init__(
        self,
        message: Any = None,
        *,
        handle: delivery.EditHandle | None = None,
        raises: Exception | None = None,
    ) -> None:
        self.message = message
        self.handle = delivery.handle_for(message) if message is not None and handle is None else handle
        self.raises = raises
        self.calls: list[tuple[discord.ui.LayoutView, list[discord.File]]] = []

    async def __call__(self, presentation: squid_ui.ext.discord.messages.payload.MessagePayload) -> Any:
        self.calls.append((presentation.layout, presentation.build_files()))
        if self.raises is not None:
            raise self.raises
        return delivery.DeliveryResult(self.message, self.handle)


class Report(Component[ComponentsV2Target]):
    """A component carrying one inline asset, so a send has files to hand over."""

    @override
    def render(self):
        return Document[ComponentsV2Target](
            (Text("summary"),),
            (Asset("report", "report.txt", "text/plain", InlineAsset(b"full report")),),
        )


class TestSend:
    """MessageRoot stages a render, calls the destination to deliver it, then commits it."""

    async def test_a_successful_send_commits_and_keeps_the_message_handle(self):
        message_root = MessageRoot(Counter(), access=Everyone(), timeout=None)
        message = message_harness()
        destination = _Destination(message)

        sent = await message_root.send(destination)

        assert isinstance(sent, delivery.Delivered)
        assert sent.settled
        assert sent.result.message is message
        assert "inc" in message_root.snapshot().handler_keys
        assert message_root.generation == 1
        assert not message_root.pending
        assert message_root.handle is not None
        assert message_root.handle.permanent

    async def test_a_failed_delivery_propagates_and_the_next_send_recovers(self):
        mounted: list[str] = []
        panel = Panel(mounted)
        message_root = MessageRoot(panel, access=Everyone(), timeout=None)
        panel.show_child = True

        with pytest.raises(discord.HTTPException):
            await message_root.send(_Destination(raises=testing.http_error(message="edit refused")))

        assert message_root.generation == 0
        assert message_root.snapshot().handler_keys == ()
        assert message_root.pending
        # A candidate that was never delivered must not fire its lifecycle hooks.
        assert mounted == []

        await message_root.send(_Destination(message_harness()))

        assert message_root.generation > 0
        assert not message_root.pending
        assert mounted == ["child"]

    async def test_the_staged_assets_reach_the_destination(self):
        message_root = MessageRoot(Report(), access=Everyone(), timeout=None)
        destination = _Destination(message_harness())

        await message_root.send(destination)

        _, files = destination.calls[0]
        assert [file.filename for file in files] == ["report.txt"]

    async def test_identical_refresh_is_suppressed_before_renderer_or_generation(self, monkeypatch) -> None:
        message_root = MessageRoot(Counter(), access=Everyone(), timeout=None)
        message: Any = message_harness()
        await message_root.send(_Destination(message))
        issued = message_root._presenter.publication.issued

        def unexpected_renderer(_timeout):
            message = "an identical refresh must not construct a renderer"
            raise AssertionError(message)

        monkeypatch.setattr(message_root._presenter, "_renderer", unexpected_renderer)

        assert await message_root.refresh() is PresentationStatus.UNCHANGED
        assert message_root._presenter.publication.issued == issued
        assert message.edit.await_count == 0


class TestEditHandles:
    @pytest.mark.parametrize("remote", [False, True])
    async def test_edit_losing_the_response_race_updates_the_source_via_webhook(self, remote: bool) -> None:
        component = Counter()
        message_root = MessageRoot(component, access=Everyone(), timeout=None)
        commit_render(message_root)
        interaction = interaction_harness()
        interaction.response.edit_message.error = (
            testing.http_error(400, code=40060, message="Interaction has already been acknowledged.")
            if remote
            else discord.InteractionResponded(interaction)
        )

        await press_label(message_root, "+1", interaction)

        interaction.response.edit_message.assert_awaited_once()
        interaction.followup.edit_message.assert_awaited_once_with(
            interaction.message.id, **interaction.response.edit_message.await_args.kwargs
        )
        assert component.count == 1
        assert not message_root.pending

    async def test_a_click_renews_an_ephemeral_message_root_for_background_refreshes(self):
        component = Counter()
        message_root = MessageRoot(component, access=Everyone(), timeout=None)
        initial = interaction_harness()
        await message_root.send(delivered_to(message_harness(ephemeral=True), handle=delivery.handle_from(initial)))
        assert message_root.handle is not None and not message_root.handle.permanent

        interaction = interaction_harness()
        await press_label(message_root, "+1", interaction)
        assert message_root.handle is not None
        assert message_root.handle.expires_at == interaction.expires_at

        component.count += 1
        await message_root.refresh()

        interaction.followup.edit_message.assert_awaited_once()
        assert interaction.followup.edit_message.await_args.args[0] == interaction.message.id
        assert not message_root.pending


class TestDestinations:
    async def test_fresh_waited_public_response_keeps_token_authority_not_message_authority(self):
        interaction = interaction_harness()
        message = message_harness(ephemeral=False)
        interaction.original_response.result = message
        component = Counter()
        message_root = MessageRoot(component, access=Everyone(), timeout=None)

        sent = await message_root.send(delivery.respond_to(interaction, ephemeral=False, wait=True))

        assert isinstance(sent, delivery.Delivered)
        assert sent.result.message is message
        assert message_root.handle is not None and not message_root.handle.permanent
        assert message_root.handle.expires_at == interaction.expires_at

        component.count += 1
        await message_root.refresh()

        interaction.edit_original_response.assert_awaited_once()
        message.edit.assert_not_awaited()


class VisibleResourcePanel(Component[ComponentsV2Target]):
    key: str = state("first")

    def __init__(self, load: Callable[[str], Awaitable[str]]) -> None:
        self._load = load

    @resource
    async def value(self) -> str:
        return await self._load(self.key)

    async def change(self, event: PressEvent) -> None:
        self.key = "second"

    @override
    def render(self):
        match self.value.status:
            case Pending(previous=previous):
                label = "pending" if previous is None else f"pending:{previous.value}"
            case Failed(error=error):
                label = f"failed:{error}"
            case Ready(value=value):
                label = f"ready:{value}"
        return [Text(label), Row((Button("change", self.change, "change"),))]


class AtomicResourcePanel(Component[ComponentsV2Target]):
    def __init__(self, load: Callable[[], Awaitable[str]]) -> None:
        self._load = load

    @resource(pending=PendingMode.ATOMIC)
    async def value(self) -> str:
        return await self._load()

    @override
    def render(self):
        match self.value.status:
            case Failed(error=error):
                return Text(f"failed:{error}")
            case Ready(value=value):
                return Text(f"ready:{value}")


class CheckpointedResourcePanel(Component[ComponentsV2Target]):
    """A panel whose first load parks at a checkpoint, so it can be superseded mid-settle."""

    def __init__(self) -> None:
        self.attempts = 0
        self.finished: list[int] = []
        self.entered = asyncio.Event()
        self.released = asyncio.Event()

    @resource(pending=PendingMode.ATOMIC)
    async def value(self) -> str:
        self.attempts += 1
        attempt = self.attempts
        if attempt == 1:
            self.entered.set()
            await self.released.wait()
        self.finished.append(attempt)
        return f"attempt-{attempt}"

    @override
    def render(self):
        match self.value.status:
            case Failed(error=error):
                return Text(f"failed:{error}")
            case Ready(value=value):
                return Text(f"ready:{value}")


class TestResourceLoading:
    async def test_visible_resource_delivers_pending_then_ready(self) -> None:
        async def load(_key: str) -> str:
            return "loaded"

        panel = VisibleResourcePanel(load)
        message: Any = message_harness()
        destination = _Destination(message)
        profiler = MemoryProfiler()
        message_root = MessageRoot(panel, access=Everyone(), profiler=profiler, timeout=None)

        await message_root.send(destination)

        assert len(destination.calls) == 1
        assert "pending" in str(destination.calls[0][0].to_components())
        message.edit.assert_awaited_once()
        assert "ready:loaded" in str(message.edit.await_args.kwargs["view"].to_components())
        assert not message_root.pending
        trace = _operation_trace(profiler, OperationKind.SEND)
        assert "resource_settle.visible" in {span.name for span in trace.spans}

    async def test_atomic_resource_delivers_only_the_settled_render(self) -> None:
        async def load() -> str:
            return "loaded"

        message: Any = message_harness()
        destination = _Destination(message)
        profiler = MemoryProfiler()
        message_root = MessageRoot(AtomicResourcePanel(load), access=Everyone(), profiler=profiler, timeout=None)

        await message_root.send(destination)

        assert len(destination.calls) == 1
        assert "ready:loaded" in str(destination.calls[0][0].to_components())
        message.edit.assert_not_awaited()
        trace = _operation_trace(profiler, OperationKind.SEND)
        assert "resource_settle.atomic" in {span.name for span in trace.spans}

    async def test_visible_failure_is_rendered_as_state(self) -> None:
        async def load(_key: str) -> str:
            message = "offline"
            raise RuntimeError(message)

        message: Any = message_harness()
        message_root = MessageRoot(VisibleResourcePanel(load), access=Everyone(), timeout=None)

        await message_root.send(_Destination(message))

        message.edit.assert_awaited_once()
        assert "failed:offline" in str(message.edit.await_args.kwargs["view"].to_components())
        assert not message_root.pending

    async def test_a_load_superseded_mid_settle_is_abandoned(self) -> None:
        """The message root cancels a blocked loader when its resource is invalidated."""
        panel = CheckpointedResourcePanel()
        message: Any = message_harness()
        destination = _Destination(message)
        message_root = MessageRoot(panel, access=Everyone(), timeout=None)

        # Without a cancellation scope, nothing releases the first loader and `send`
        # never returns. The deadline turns that hang into a test failure.
        with anyio.fail_after(5):
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(message_root.send, destination)
                await panel.entered.wait()
                panel.value.invalidate()

        assert "ready:attempt-2" in str(destination.calls[0][0].to_components())
        assert panel.finished == [2], "the superseded loader stopped instead of running on"
        assert not panel.released.is_set(), "nothing had to release it, which is the point"


class Leaf(Component[ComponentsV2Target]):
    """A component that only knows what it renders once its `on_load` has run."""

    label: str = state("")

    def __init__(self, log: list[str], name: str = "leaf") -> None:
        self.log = log
        self.name = name

    @override
    async def on_load(self) -> None:
        self.log.append(f"load:{self.name}")
        self.label = f"{self.name} loaded"

    @override
    def render(self):
        self.log.append(f"render:{self.name}")
        return Text(self.label)


class Siblings(Component[ComponentsV2Target]):
    """Two children that enter the tree together, so their loads share one task group."""

    def __init__(
        self,
        log: list[str],
        *,
        first: Component[ComponentsV2Target],
        second: Component[ComponentsV2Target],
    ) -> None:
        self.log = log
        self.first = first
        self.second = second

    @override
    def render(self):
        return [self.first.keyed("first"), self.second.keyed("second")]


class TestLoading:
    """`on_load` runs before the first render that would show the component."""

    async def test_siblings_load_together_and_coalesce_into_one_paint(self):
        log: list[str] = []
        started = anyio.Event()

        class Slow(Leaf):
            @override
            async def on_load(self) -> None:
                started.set()
                await super().on_load()

        class Waits(Leaf):
            @override
            async def on_load(self) -> None:
                # Deadlocks unless the sibling is genuinely in flight at the same time.
                await started.wait()
                await super().on_load()

        component = Siblings(log, first=Waits(log, "waits"), second=Slow(log, "slow"))
        message_root = MessageRoot(component, access=Everyone(), timeout=None)
        destination = _Destination(message_harness())

        with anyio.fail_after(5):
            await message_root.send(destination)

        assert len(destination.calls) == 1
        rendered = str(destination.calls[0][0].to_components())
        assert "waits loaded" in rendered
        assert "slow loaded" in rendered

    async def test_a_failed_load_delivers_nothing_and_stays_retryable(self):
        attempts: list[int] = []

        class Flaky(Component[ComponentsV2Target]):
            label: str = state("")

            @override
            async def on_load(self) -> None:
                attempts.append(1)
                if len(attempts) == 1:
                    message = "the database is down"
                    raise RuntimeError(message)
                self.label = "loaded"

            @override
            def render(self):
                return Text(self.label)

        message_root = MessageRoot(Flaky(), access=Everyone(), timeout=None)
        destination = _Destination(message_harness())

        with pytest.raises(RuntimeError, match="the database is down"):
            await message_root.send(destination)

        assert destination.calls == []
        assert message_root.generation == 0

        await message_root.send(destination)

        assert len(attempts) == 2
        assert "loaded" in str(destination.calls[0][0].to_components())


class _GuardedPanel(Component[ComponentsV2Target]):
    """One semantic action whose admission and busy policy the test supplies."""

    count: int = state(0)

    def __init__(
        self,
        *,
        guard: ui.guards.Guard | None = None,
        busy: ui.interactions.BusySpec | None = None,
        mode: ActionMode = ActionMode.EXCLUSIVE,
        run: Callable[[], Awaitable[Any]] | None = None,
    ) -> None:
        self.guard = guard
        self.busy = busy
        self.mode = mode
        self.run = run

    @override
    def render(self):
        return ui.actions(
            ui.action(
                "Go",
                self.go,
                key="go",
                guard=self.guard,
                busy=self.busy,
                mode=self.mode,
            ),
            key="panel",
            overflow="menu",
        )

    async def go(self, event: ActionEvent) -> None:
        if self.run is not None:
            await self.run()
        self.count += 1


def _notice_text(interaction: Any) -> list[str]:
    view = interaction.response.send_message.await_args.kwargs["view"]
    return [item.content for item in view.walk_children() if isinstance(item, discord.ui.TextDisplay)]


class TestGuards:
    async def test_a_denial_runs_no_handler_and_costs_one_ephemeral_message(self):
        panel = _GuardedPanel(guard=ui.guards.when(lambda event: False, reason="Not for you."))
        message_root = MessageRoot(panel, access=Everyone(), timeout=None)
        commit_render(message_root)
        generation = message_root.generation
        interaction = interaction_harness()

        await press_label(message_root, "Go", interaction)

        assert panel.count == 0
        assert message_root.generation == generation
        assert _notice_text(interaction) == ["Not for you."]
        assert interaction.response.send_message.await_args.kwargs["ephemeral"] is True

    async def test_a_form_trigger_guards_the_press_and_not_the_submission(self):
        submitted = AsyncCallRecorder()
        spec = FormSpec("Rename", (TextField(key="name", label="Name"),))

        class Panel(Component[ComponentsV2Target]):
            seen: int = state(0)

            @override
            def render(self):
                return sl_form("Rename", spec, key="rename", on_submit=submitted, guard=ui.guards.once())

        message_root = MessageRoot(Panel(), access=Everyone(), timeout=None)
        commit_render(message_root)

        opened = interaction_harness()
        await press_label(message_root, "Rename", opened)
        assert opened.response.send_modal.await_count == 1

        refused = interaction_harness()
        await press_label(message_root, "Rename", refused)
        assert refused.response.send_modal.await_count == 0

        # The submission completes a press already admitted, so `once` does not eat it.
        await message_root.dispatch_submit("rename", interaction_harness(), spec, {"name": "Ada"}, submitted)
        submitted.assert_awaited_once()


class TestBusyFeedback:
    @staticmethod
    def _labels(view: discord.ui.LayoutView) -> list[tuple[object, bool]]:
        return [(item.label, item.disabled) for item in view.walk_children() if isinstance(item, discord.ui.Button)]

    @staticmethod
    async def _press(message_root: MessageRoot, interaction: Any, release: asyncio.Event) -> None:
        """Dispatch a press whose handler is held open until the interim has painted."""

        async def press() -> None:
            await press_label(message_root, "Go", interaction)

        async with anyio.create_task_group() as tasks:
            tasks.start_soon(press)
            while not interaction.response.edit_message.await_count:
                await asyncio.sleep(0)
            release.set()

    async def test_a_slow_handler_disables_the_panel_and_relabels_the_press(self):
        release = asyncio.Event()
        panel = _GuardedPanel(busy=ui.interactions.BusySpec(pending="Rendering…"), run=release.wait)
        message_root = MessageRoot(panel, access=Everyone(), timeout=None, pending_after=0)
        commit_render(message_root)
        interaction = interaction_harness()

        await self._press(message_root, interaction, release)

        interim = interaction.response.edit_message.await_args.kwargs["view"]
        assert self._labels(interim) == [("Rendering…", True)]
        # The interim edit answered the click, so nothing deferred it.
        assert interaction.response.defer.await_count == 0
        assert panel.count == 1
        final = interaction.followup.edit_message.await_args.kwargs["view"]
        assert self._labels(final) == [("Go", False)]

    async def test_a_slow_load_behind_an_unchanged_screen_paints_busy(self):
        """A page turn that keeps the old page while loading still shows it is working."""
        release = asyncio.Event()

        class QuietPanel(Component[ComponentsV2Target]):
            key: str = state("first")

            @resource
            async def value(self) -> str:
                if self.key == "second":
                    await release.wait()
                return self.key

            async def go(self, event: PressEvent) -> None:
                self.key = "second"

            @override
            def render(self):
                status = self.value.status
                shown = status.previous if isinstance(status, Pending) else status
                return [Text(shown.value if isinstance(shown, Ready) else "…"), Row((Button("Go", self.go, "go"),))]

        message_root = MessageRoot(QuietPanel(), access=Everyone(), timeout=None, pending_after=0)
        await message_root.send(_Destination(message_harness()))
        interaction = interaction_harness()

        await self._press(message_root, interaction, release)

        interim = interaction.response.edit_message.await_args.kwargs["view"]
        assert self._labels(interim) == [("Working…", True)]
        final = interaction.followup.edit_message.await_args.kwargs["view"]
        assert self._labels(final) == [("Go", False)]
        assert "second" in str(final.to_components())
