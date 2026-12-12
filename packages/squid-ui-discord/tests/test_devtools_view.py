"""Developer inspectors list message roots, show runtime state, and control permitted operations."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any, override

import anyio
import discord

import squid_ui as sl
import squid_ui.ext.discord
from squid_reactivity import EventLedger
from squid_reactivity.diagnostics import OperationEventSnapshot
from squid_storage import MemorySessionStore, SessionRecord
from squid_ui.ext.discord import Everyone, MessageRoot, Owner
from squid_ui.ext.discord import testing as sd
from squid_ui.ext.discord.devtools.presentation import (
    diagnostic_section,
    metrics_text,
    operational_attachment,
    plan_text,
    scene_attachment,
)
from squid_ui.ext.discord.devtools.runtime import DevToolsPolicy, DevToolsRuntime
from squid_ui.ext.discord.devtools.views import (
    DevToolsSection,
    MessageRootInspector,
    OperationalInspector,
)
from squid_ui.ext.discord.durability import ComponentRegistry, DiscordFrontend, DurableSessionRuntime
from squid_ui.ext.discord.messages.scheduler import MessageRootScheduler
from squid_ui.ext.discord.primitives import Button, Heading, Row, Text
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import assert_within_limits, commit_render, delivered_to, interaction_harness


class Subject(sl.Component[ComponentsV2Target]):
    """A stand-in for whatever panel the owner is actually debugging."""

    opened: bool = sl.state(False)

    @sl.computed
    def label(self) -> str:
        return "open" if self.opened else "closed"

    @sl.computed
    def unread(self) -> str:
        """Never rendered, so never evaluated -- which the inspector should say."""
        return "unused"

    @override
    def render(self):
        return [
            Heading("Subject"),
            Text(f"opened: {self.opened} ({self.label})"),
            Row((Button(label="Open", on_click=self._open, key="open"),)),
        ]

    async def _open(self, event: sl.PressEvent) -> None:
        self.opened = True


async def live_subject(**kwargs: Any) -> MessageRoot:
    message_root = MessageRoot(Subject(), access=kwargs.pop("access", Everyone()), **kwargs)
    await message_root.send(delivered_to(squid_ui.ext.discord.testing.message_harness(message_id=42)))
    return message_root


def message_root_inspector(inspector: MessageRootInspector) -> tuple[MessageRoot, discord.ui.LayoutView]:
    message_root = MessageRoot(inspector, access=Owner(1))
    return message_root, commit_render(message_root)


class TestList:
    async def test_it_lists_a_live_message_root_with_a_link_to_its_message(self) -> None:
        subject = await live_subject()
        _, view = message_root_inspector(MessageRootInspector())

        body = "\n".join(sd.payload_texts(view))
        assert subject.id in body
        assert "Subject" in body
        assert "/42" in body

    def test_an_empty_process_says_so_rather_than_drawing_a_dead_picker(self) -> None:
        _, view = message_root_inspector(MessageRootInspector())

        assert "Nothing is mounted" in "\n".join(sd.payload_texts(view))
        assert not [item for item in view.walk_children() if isinstance(item, discord.ui.Select)]

    async def test_the_picker_opens_the_chosen_root(self) -> None:
        subject = await live_subject()
        inspector = MessageRootInspector()
        message_root, _ = message_root_inspector(inspector)

        await message_root.dispatch("open", interaction_harness(), [subject.id])

        assert inspector.focus == subject.id
        body = "\n".join(sd.payload_texts(commit_render(message_root)))
        assert f"MessageRoot {subject.id}" in sl.text.source_text(sl.md(body), format="plain")

    async def test_it_marks_itself_in_its_own_list(self) -> None:
        inspector = MessageRootInspector()
        message_root, _ = message_root_inspector(inspector)
        inspector.own_id = message_root.id

        assert "(this panel)" in "\n".join(sd.payload_texts(commit_render(message_root)))


class TestDetail:
    async def test_a_detail_view_reports_state_plan_and_handlers(self) -> None:
        subject = await live_subject(access=Owner(7))
        await subject.refresh()
        _, view = message_root_inspector(MessageRootInspector(focus=subject.id))

        body = "\n".join(sd.payload_texts(view))
        assert "'opened': False" in body
        assert "<@7>" in body
        assert "open" in body
        assert "target evaluations" in body
        assert "1 suppressed" in body

    async def test_a_detail_view_distinguishes_an_armed_dirty_application(self) -> None:
        now = datetime.now(UTC)
        scheduler = MessageRootScheduler(clock=lambda: now)
        interaction = interaction_harness(message_id=42)
        interaction.expires_at = now + timedelta(seconds=30)
        subject = MessageRoot(
            Subject(),
            access=Everyone(),
            scheduler=scheduler,
            timeout=None,
            expiry=squid_ui.ext.discord.RenewEphemeral(warning=60),
        )
        await subject.send(
            delivered_to(
                squid_ui.ext.discord.testing.message_harness(message_id=42, ephemeral=True),
                handle=squid_ui.ext.discord.delivery.handle_from(interaction),
            )
        )
        assert subject.handle is not None
        assert subject._presenter.delivery.queue_expiry(now)
        await subject.refresh()
        subject.invalidate()

        _, view = message_root_inspector(MessageRootInspector(focus=subject.id))
        body = "\n".join(sd.payload_texts(view))

        assert "renewal armed" in body
        assert "dirty" in body
        assert "edit handle 30s left" in body

    async def test_a_detail_view_reports_cell_versions_and_computed_sources(self) -> None:
        subject = await live_subject()
        await subject.dispatch("open", interaction_harness(message_id=42))
        _, view = message_root_inspector(MessageRootInspector(focus=subject.id))

        body = "\n".join(sd.payload_texts(view))
        assert "opened v1" in body
        assert "label v2 <- $.opened" in body
        assert "unread (never evaluated)" in body

    async def test_it_reflects_the_subject_changing_under_it(self) -> None:
        subject = await live_subject()
        inspector = MessageRootInspector(focus=subject.id)
        message_root, _ = message_root_inspector(inspector)
        await subject.dispatch("open", interaction_harness(message_id=42))

        # The subject changed outside the inspector's own state. Refresh must invalidate the
        # inspector, or its message would keep showing the old snapshot.
        await message_root.dispatch("refresh", interaction_harness())

        assert "'opened': True" in "\n".join(sd.payload_texts(commit_render(message_root)))

    async def test_a_message_root_that_finished_while_the_panel_was_open_falls_back_to_the_list(self) -> None:
        subject = await live_subject()
        inspector = MessageRootInspector(focus=subject.id)
        message_root, _ = message_root_inspector(inspector)
        await subject.finish(disable=False)

        await message_root.dispatch("refresh", interaction_harness())
        body = "\n".join(sd.payload_texts(commit_render(message_root)))

        assert "no longer live" in body
        assert "Message roots" in body

    async def test_back_returns_to_the_list(self) -> None:
        subject = await live_subject()
        inspector = MessageRootInspector(focus=subject.id)
        message_root, _ = message_root_inspector(inspector)

        await message_root.dispatch("back", interaction_harness())

        assert inspector.focus is None

    async def test_a_manager_key_labels_its_root(self) -> None:
        manager = squid_ui.ext.discord.SessionManager()
        subject = MessageRoot(Subject(), access=Everyone())
        await manager.open(subject, delivered_to(squid_ui.ext.discord.testing.message_harness()), key=("editor", 7))

        _, view = message_root_inspector(MessageRootInspector(manager=manager))

        assert "('editor', 7)" in "\n".join(sd.payload_texts(view))


class TestSceneDump:
    async def test_it_serializes_the_committed_scene(self) -> None:
        subject = await live_subject()

        asset = scene_attachment(subject.snapshot())

        assert asset is not None
        assert asset.name.endswith(".json")
        assert isinstance(asset.source, sl.assets.InlineAsset)
        assert sl.scene.Codec.loads(asset.source.data.decode()) == subject.snapshot().scene

    def test_a_message_root_with_no_committed_render_has_no_scene(self) -> None:
        assert scene_attachment(MessageRoot(Subject(), access=Everyone()).snapshot()) is None


class TestPlanDiagnostics:
    async def test_plan_and_metrics_render_the_retained_result(self) -> None:
        subject = await live_subject()
        snapshot = subject.snapshot()

        assert snapshot.report is not None
        assert snapshot.report.scene_fingerprint in plan_text(snapshot)
        assert snapshot.metrics is not None
        assert snapshot.metrics.target_evaluations > 0
        assert f"target_evaluations: {snapshot.metrics.target_evaluations}" in metrics_text(snapshot)
        assert "cache:" in metrics_text(snapshot)

    def test_uncommitted_mounts_explain_missing_diagnostics(self) -> None:
        snapshot = MessageRoot(Subject(), access=Everyone()).snapshot()

        assert "no plan report" in plan_text(snapshot)
        assert "no planner metrics" in metrics_text(snapshot)


class TestOperationalInspectorSections:
    async def test_tabs_switch_in_place_and_mark_the_current_selection(self) -> None:
        inspector = OperationalInspector(DevToolsRuntime())
        root = MessageRoot(inspector, access=Owner(1))
        await root.send(delivered_to(sd.message_harness()))

        for section in DevToolsSection:
            await root.dispatch("section", interaction_harness(), values=[section.value])

            view = commit_render(root)
            assert_within_limits(view)
            (picker,) = (
                item
                for item in view.walk_children()
                if isinstance(item, discord.ui.Select) and any(option.value == "overview" for option in item.options)
            )
            assert {option.value for option in picker.options} == set(DevToolsSection)
            assert [option.value for option in picker.options if option.default] == [section.value]
            assert inspector.section == section
            assert not root.finished

    async def test_repair_pages_a_full_activity_log_without_running_the_old_control(self) -> None:
        ledger = EventLedger()
        inspector = OperationalInspector(DevToolsRuntime(), action_ledger=ledger)
        async with sd.stage(inspector) as ui:
            await ui.select("section", ["activity"])
            for index in range(20):
                ledger.accept(
                    OperationEventSnapshot(
                        f"event-{index:02}", None, None, "publish." + "x" * 210, "succeeded", datetime.now(UTC)
                    )
                )
            # A committed change missed delivery. The next exclusive control must redraw it.
            ui.root._presenter.publication.mark_behind()
            await ui.press("close")
            assert not ui.root.finished
            assert "event-00" in str(ui.texts())
            for _ in range(5):
                if "Dispatch timeline" in str(ui.texts()):
                    break
                await ui.press("__cursor_next.activity")
            assert "Dispatch timeline" in str(ui.texts())
            assert "event-19" in str(ui.texts())
            await ui.press("back")
            assert "Operational dashboard" in str(ui.texts())

    def test_large_diagnostic_dump_preserves_the_full_text_in_a_download(self) -> None:
        body = "state value\n" * 5000
        section = diagnostic_section("Runtime diagnostics", body, key="runtime-detail")
        download = section.children[-1]
        assert isinstance(download, sl.semantic.Download)
        assert isinstance(download.asset.source, sl.assets.InlineAsset)
        assert download.asset.source.data.decode() == body

    async def test_inspect_delivered_components(self) -> None:
        subject = await live_subject()
        inspector = OperationalInspector(DevToolsRuntime())
        inspector.section = "roots"
        inspector.message_root_id = subject.id
        async with sd.stage(inspector) as ui:
            for selector, expected in (
                ("", "Open"),
                ('Button[label="Open"]', "Open"),
                ("Button[", "expected an attribute name"),
                ("Modal", "No matching components."),
            ):
                form = await ui.press_for_form("inspect-components")
                await form.submit({"selector": selector})
                rendered = str(ui.texts())
                assert expected.lower() in rendered.lower()
                assert inspector.component_selector == selector
            await ui.press("back")
            assert inspector.message_root_id == subject.id
            assert inspector.component_selector is None

    async def test_root_diagnostics_and_back_follow_the_dashboard_hierarchy(self) -> None:
        subject = await live_subject()
        inspector = OperationalInspector(DevToolsRuntime())
        async with sd.stage(inspector) as ui:
            await ui.select("section", ["roots"])
            await ui.select("message root", [subject.id])
            assert "Component state" not in str(ui.texts())
            await ui.press("diagnostics")
            assert "Component state" in str(ui.texts())
            await ui.press("back")
            assert inspector.message_root_id == subject.id
            assert not inspector.showing_diagnostics
            await ui.press("back")
            assert "Message roots" in str(ui.texts())
            await ui.press("back")
            assert "Operational dashboard" in str(ui.texts())

    async def test_switching_tabs_clears_detail_and_confirmation_state(self) -> None:
        inspector = OperationalInspector(DevToolsRuntime())
        inspector.section = "sessions"
        inspector.session_id = "old-session"
        inspector.message_root_id = "old-root"
        inspector.confirming_session = "old-session"
        inspector.confirming_action = "purge_persistence"
        inspector.selected_records = ("old-record",)
        root = MessageRoot(inspector, access=Owner(1))
        await root.send(delivered_to(sd.message_harness()))

        await root.dispatch("section", interaction_harness(), values=["roots"])

        assert inspector.section == "roots"
        assert (inspector.session_id, inspector.message_root_id) == (None, None)
        assert (inspector.confirming_session, inspector.confirming_action) == (None, None)
        assert inspector.selected_records == ()

    async def test_root_and_session_detail_panels_render(self) -> None:
        manager = squid_ui.ext.discord.SessionManager()
        subject = MessageRoot(Subject(), access=Everyone())
        opened = await manager.open(subject, delivered_to(sd.message_harness()))
        assert isinstance(opened, squid_ui.ext.discord.sessions.Opened)
        runtime = DevToolsRuntime(sessions=manager)
        inspector = OperationalInspector(runtime)

        inspector.section = "roots"
        inspector.message_root_id = subject.id
        assert list(inspector.render())

        (session,) = runtime.snapshot().sessions
        inspector.section = "sessions"
        inspector.session_id = session.id
        body = "\n".join(sd.payload_texts(commit_render(MessageRoot(inspector, access=Owner(1)))))
        assert f"Session {session.id}" in body
        assert subject.id in sl.text.source_text(sl.md(body), format="plain")

    def test_overview_snapshot_download_is_round_trippable_json(self) -> None:
        asset = operational_attachment(DevToolsRuntime().snapshot())

        assert isinstance(asset.source, sl.assets.InlineAsset)
        payload = json.loads(asset.source.data)
        assert payload["sessions"] == []
        assert payload["message_roots"] == []

    def test_mutation_controls_are_omitted_by_default_and_explicitly_enabled(self) -> None:
        read_only = OperationalInspector(DevToolsRuntime())
        read_only.section = "queues"
        writable = OperationalInspector(DevToolsRuntime(policy=DevToolsPolicy.full_access()))
        writable.section = "queues"

        read_only_view = commit_render(MessageRoot(read_only, access=Owner(1)))
        writable_view = commit_render(MessageRoot(writable, access=Owner(1)))

        read_only_labels = {
            item.label for item in read_only_view.walk_children() if isinstance(item, discord.ui.Button)
        }
        writable_labels = {item.label for item in writable_view.walk_children() if isinstance(item, discord.ui.Button)}
        assert "Wait for idle" not in read_only_labels
        assert "Wait for idle" in writable_labels


async def test_confirm_close_session_runs_after_inspector_action_commits() -> None:
    manager = squid_ui.ext.discord.SessionManager()
    subject = MessageRoot(Subject(), access=Everyone())
    opened = await manager.open(subject, delivered_to(sd.message_harness()))
    assert isinstance(opened, squid_ui.ext.discord.sessions.Opened)
    inspector = OperationalInspector(DevToolsRuntime(sessions=manager, policy=DevToolsPolicy.full_access()))
    inspector.section = "sessions"
    inspector.session_id = opened.session.id
    inspector.confirming_session = opened.session.id
    root = MessageRoot(inspector, access=Everyone())
    await root.send(delivered_to(sd.message_harness()))

    await root.dispatch("confirm-close", interaction_harness())

    assert subject.finished
    assert inspector.session_id is None
    assert inspector.confirming_session is None
    assert inspector.notice is not None
    assert sl.text.source_text(inspector.notice) == f"Session `{opened.session.id}` closed."
    assert not root.finished
    await root.finish()


async def test_inspector_can_refresh_its_own_root_after_dispatch() -> None:
    inspector = OperationalInspector(DevToolsRuntime(policy=DevToolsPolicy.full_access()))
    root = MessageRoot(inspector, access=Everyone())
    inspector.section = "roots"
    inspector.message_root_id = root.id
    await root.send(delivered_to(sd.message_harness()))

    await root.refresh()
    with anyio.fail_after(2):
        await root.dispatch("refresh-root", interaction_harness())

    assert inspector.notice == "message root refreshed"
    assert root.generation > 1


class InspectableStore(MemorySessionStore):
    def __init__(self) -> None:
        super().__init__()
        self.reads = 0
        self.unavailable = False

    @override
    async def list(self) -> tuple[SessionRecord, ...]:
        self.reads += 1
        if self.unavailable:
            raise RuntimeError("store unavailable")
        return await super().list()


async def test_persistence_records_load_on_demand_and_purge_after_confirmation() -> None:
    store = InspectableStore()
    client = discord.Client(intents=discord.Intents.none())
    durable = DurableSessionRuntime(
        sessions=squid_ui.ext.discord.SessionManager(),
        components=ComponentRegistry(),
        store=store,
        frontend=DiscordFrontend(client),
    )
    async with anyio.create_task_group() as tasks:
        await tasks.start(durable.run)
        reservation = await store.reserve("test", "seed", 30)
        assert reservation is not None
        claim = await store.commit(
            reservation, key="saved-panel", snapshot_payload="{}", record_payload="{}", victims=(), lease_seconds=30
        )
        assert claim is not None
        assert await store.release(claim)
        store.reads = 0
        inspector = OperationalInspector(DevToolsRuntime(durable=durable, policy=DevToolsPolicy.full_access()))
        root = MessageRoot(inspector, access=Everyone())
        await root.send(delivered_to(sd.message_harness()))
        assert store.reads == 0

        await root.dispatch("section", interaction_harness(), values=["persistence"])
        assert store.reads == 1
        assert isinstance(inspector.persistence_records.status, sl.resources.Ready)
        assert inspector.persistence_records.status.value[0].key == "saved-panel"

        await root.dispatch("purge-records", interaction_harness(), values=["saved-panel"])
        await root.dispatch("purge", interaction_harness())
        assert await store.load("saved-panel") is not None
        await root.dispatch("confirm-purge", interaction_harness())
        assert await store.load("saved-panel") is None
        assert inspector.selected_records == ()
        assert inspector.notice == "Persistence purge completed; deleted=1."
        assert store.reads == 2

        await root.dispatch("back", interaction_harness())
        await root.dispatch("refresh", interaction_harness())
        assert store.reads == 2
        tasks.cancel_scope.cancel()
    await client.close()


async def test_persistence_record_failure_is_displayed_and_can_be_retried() -> None:
    store = InspectableStore()
    store.unavailable = True
    client = discord.Client(intents=discord.Intents.none())
    durable = DurableSessionRuntime(
        sessions=squid_ui.ext.discord.SessionManager(),
        components=ComponentRegistry(),
        store=store,
        frontend=DiscordFrontend(client),
    )
    inspector = OperationalInspector(DevToolsRuntime(durable=durable))
    inspector.section = "persistence"
    root = MessageRoot(inspector, access=Everyone())
    message = sd.message_harness()
    await root.send(delivered_to(message))
    assert isinstance(inspector.persistence_records.status, sl.resources.Failed)
    assert "store unavailable" in str(commit_render(root).to_components())

    store.unavailable = False
    await root.dispatch("refresh", interaction_harness())
    assert isinstance(inspector.persistence_records.status, sl.resources.Ready)
    assert store.reads == 2
    await client.close()
