"""Discord dashboards for live message roots and operational diagnostics.

The host authorizes access before opening a dashboard. Labels remain untranslated
because the panels primarily display Python identifiers and diagnostic event codes.
"""

from collections.abc import Awaitable, Callable, Sequence
from enum import StrEnum
from functools import partial
from typing import override

import discord
import squid_ui as ui

# The package this module belongs to, imported by name so the devtools panel reads the way
# a host would write it. Safe despite `__init__` importing this module: every use below is
# either a deferred annotation or inside a function body, so nothing resolves at import.
import squid_ui.ext.discord
from squid_reactivity import transaction
from squid_reactivity.diagnostics import (
    EventLedger,
)
from squid_ui.ext.discord.devtools.capture import Inspection
from squid_ui.ext.discord.devtools.presentation import (
    Condition,
    RootInspection,
    component_state,
    diagnostic_section,
    dump,
    dump_lines,
    durable_summary,
    duration_text,
    event_summary,
    health,
    members,
    operational_attachment,
    plan_text,
    plural,
    preparation,
    presentation_state,
    profile_summary,
    reactivity,
    recovery_summary,
    scene_attachment,
    scheduler_summary,
    topic_summary,
    trace_summary,
)
from squid_ui.ext.discord.devtools.runtime import (
    DevToolsAction,
    DevToolsRuntime,
    DurableRecordInspection,
    OperationalSnapshot,
    SessionInspection,
)
from squid_ui.paths import ROOT, ComponentPath

PAGE_SIZE = 8
"""Rows per page in every list, so each page's picker offers exactly the rows shown."""


class DevToolsSection(StrEnum):
    """Stable deep-link targets in the operational dashboard."""

    OVERVIEW = "overview"
    RUNTIME = "runtime"
    ROOTS = "roots"
    SESSIONS = "sessions"
    ROUTES = "routes"
    ACTIVITY = "activity"
    QUEUES = "queues"
    PROFILE = "profile"
    PERSISTENCE = "persistence"


class OperationalInspector(ui.Component):
    """The process-wide operational dashboard for the development owner."""

    section: str = ui.state("overview")
    message_root_id: str | None = ui.state(None)
    session_id: str | None = ui.state(None)
    revision: int = ui.state(0)
    notice: ui.TextLike | None = ui.state(None)
    component_trail: tuple[ComponentPath, ...] = ui.state(())
    """Component paths opened in the selected message root; Back returns along them."""
    view: str = ui.state("Summary")
    control: str | None = ui.state(None)
    exporting: bool = ui.state(False)
    showing_raw: bool = ui.state(False)
    confirming_session: str | None = ui.state(None)
    confirming_action: str | None = ui.state(None)
    selected_records: tuple[str, ...] = ui.state(())

    def __init__(
        self,
        runtime: DevToolsRuntime,
        *,
        client: discord.Client | None = None,
        action_ledger: EventLedger | None = None,
    ) -> None:
        self._devtools_runtime = runtime
        self._client = client
        self._action_ledger = action_ledger

    @ui.resource(pending=ui.resources.PendingMode.EXPLICIT)
    async def persistence_records(self) -> tuple[DurableRecordInspection, ...]:
        """Load persisted record metadata while the persistence section exists."""
        return await self._devtools_runtime.records()

    @ui.computed
    def list_snapshot(self) -> OperationalSnapshot:
        """Keep the live picker stable until its reader refreshes it."""
        _ = self.revision
        return self._devtools_runtime.snapshot()

    @override
    def render(self) -> ui.DocumentLike:
        snapshot = (
            self.list_snapshot
            if self.section in (DevToolsSection.ROOTS, DevToolsSection.OVERVIEW)
            else self._devtools_runtime.snapshot()
        )
        if self.message_root_id is not None:
            nodes = self._inspect(self.message_root_id)
        elif self.section in (DevToolsSection.ROOTS, DevToolsSection.OVERVIEW):
            nodes = self._messages(snapshot)
        elif self.section == DevToolsSection.SESSIONS:
            nodes = self._sessions(snapshot)
        elif self.section == DevToolsSection.ROUTES:
            nodes = self._routes()
        elif self.section == DevToolsSection.ACTIVITY:
            nodes = self._activity(snapshot)
        elif self.section == DevToolsSection.QUEUES:
            nodes = self._queues(snapshot)
        elif self.section == DevToolsSection.PROFILE:
            nodes = self._profile(snapshot)
        elif self.section == DevToolsSection.PERSISTENCE:
            nodes = self._persistence(snapshot)
        else:
            nodes = self._overview(snapshot)
        if self.notice is None:
            return tuple(nodes)
        return (ui.status(self.notice, tone=ui.Tone.INFO), *nodes)

    def _messages(self, snapshot: OperationalSnapshot) -> Sequence[ui.Conditional[ui.LayoutNode]]:
        messages = [
            item
            for item in snapshot.message_roots
            if (live := squid_ui.ext.discord.live.find(item.id)) is not None
            and not isinstance(live.component, OperationalInspector)
        ]
        rows: list[ui.TextLike] = []
        choices = []
        for item in sorted(messages, key=lambda m: (not m.pending, m.idle)):
            name = item.component.rsplit(".", 1)[-1]
            condition = Condition.of(item).word
            summary = f"{condition} · used {duration_text(item.idle)} ago"
            rows.append(ui.md(t"**{name}** · `{item.id}` · {summary}"))
            choices.append(ui.choice(f"{name} · {item.id}", key=item.id, description=summary))
        tone, verdict = health(snapshot)
        return (
            ui.heading(f"Squid UI · {plural(len(rows), 'live message')}"),
            ui.status(verdict, tone=tone),
            self._picker(rows, choices, key="messages", on_change=self._open_root, placeholder="Inspect a message")
            if rows
            else ui.paragraph("Open a bot screen, then refresh."),
            ui.action_row(
                ui.action("Activity", partial(self._open_section, DevToolsSection.ACTIVITY), key="activity"),
                ui.action("Runtime", partial(self._open_section, DevToolsSection.RUNTIME), key="runtime"),
                ui.action("Refresh", self._refresh, key="refresh"),
            ),
        )

    def _overview(self, snapshot: OperationalSnapshot) -> Sequence[ui.Conditional[ui.LayoutNode]]:
        return (
            ui.section(
                ui.bullets(
                    f"{plural(len(snapshot.sessions), 'session')} active.",
                    scheduler_summary(snapshot.scheduler),
                    topic_summary(snapshot.topics),
                    profile_summary(snapshot.profiler),
                    durable_summary(snapshot.durable),
                    key="overview",
                ),
                ui.download(
                    operational_attachment(snapshot),
                    label="Runtime details",
                    key="operational-snapshot",
                    description="Private diagnostic data for this process",
                ),
                title=ui.heading("Runtime"),
            ),
            self._section_choices(),
            self._controls(back=True),
        )

    def _inspect(self, root_id: str) -> Sequence[ui.Conditional[ui.LayoutNode]]:
        root = squid_ui.ext.discord.live.find(root_id)
        if root is None or isinstance(root.component, OperationalInspector):
            return ui.status("This message has closed or is unavailable.", tone=ui.Tone.WARNING), self._controls(
                back=True
            )
        if self.showing_raw:
            return self._raw(root)
        inspection = RootInspection(root)
        capture = Inspection.capture(inspection)
        path = self.component_trail[-1] if self.component_trail else ROOT
        if path not in inspection.components:
            return ui.status("This component is no longer mounted."), self._controls(back=True)
        if self.exporting:
            asset = ui.assets.Asset(
                key="inspection",
                name="squid-inspection.json",
                media_type="application/json",
                source=ui.assets.InlineAsset(capture.export()),
            )
            return (
                ui.heading("Export inspection"),
                ui.paragraph(
                    "Open this snapshot in browser DevTools. Text, control keys and private values are withheld."
                ),
                ui.download(asset, key="inspection", label="Download inspection"),
                self._controls(back=True),
            )
        actions = [ui.action("Refresh", self._refresh, key="refresh"), ui.action("Export", self._export, key="export")]
        if self._devtools_runtime.policy.permits(DevToolsAction.REFRESH_MOUNT):
            actions.append(ui.action("Redraw message", self._refresh_selected_root, key="refresh-root"))
        actions.append(ui.action("Back", self._back, key="back"))
        selected = next(item for item in capture.components if item.path == path)
        heading = inspection.trail(path)
        if self.control:
            heading += f" / {self.control}"
        operations = [
            op
            for op in capture.activity
            if op.kind != "dispatch"
            or (op.name == self.control if self.control else path == ROOT or inspection.owner(op.name) == path)
        ]
        latest = next((op for op in operations if op.kind == "dispatch"), None)
        status = inspection.condition.sentence
        if not selected.visible:
            status = "Mounted, hidden from the delivered message."
        elif self.control and self.control not in selected.controls:
            status = "This control is absent from the current delivery."
        outcome = next((op for op in capture.activity if op.delivery in {"written", "failed"}), None)
        if outcome and outcome.delivery == "failed":
            status = f"Delivery failed. Last successful generation · {capture.generation}."
        facts: list[ui.TextLike] = []
        if self.view == "State":
            facts.extend(inspection.state(path))
            facts.extend(f"Control · {key}" for key in selected.controls)
        elif self.view == "Layout":
            facts.extend(capture.layout)
            facts.extend(
                f"{axis.replace('_', ' ')} · {used:,} / {limit:,}" for axis, (used, limit) in capture.budget.items()
            )
            facts.extend(
                f"{key} · {offer}" for key, offer in capture.offers if self.control and self.control in key.split("/")
            )
        elif self.view == "Activity":
            facts.extend(selected.redraw)
            facts.extend(f"{op.name} · {op.delivery or op.outcome} · {op.milliseconds:g} ms" for op in operations)
            if not operations:
                facts.append("No operations recorded for this selection.")
        elif self.view == "Performance":
            facts.append(f"{plural(capture.suppressed, 'unchanged render')} skipped.")
            if selected.loading:
                facts.append(selected.loading)
            facts.extend(f"{op.name} · {op.milliseconds:g} ms · {plural(op.writes, 'write')}" for op in operations)
        else:
            if latest:
                facts.append(f"Last action · {latest.name} · {latest.milliseconds:g} ms")
            if self.control:
                facts.append(f"Owned by {selected.name}.")
            elif not self.component_trail:
                facts.append(inspection.summary())
            facts.extend(selected.redraw)
            facts.append(
                f"{plural(len(selected.controls), 'control')} · {plural(len(inspection.children(path)), 'child component')}"
            )
        views = ("Summary", "State", "Layout", "Activity", "Performance", "Details")
        children = inspection.children(path)
        choices = [
            ui.choice(f"{inspection.name(child)} · {child}", key=f"node-{i}") for i, child in enumerate(children)
        ]
        choices.extend(ui.choice(key, key=f"action-{i}") for i, key in enumerate(selected.controls))
        return (
            ui.heading(heading),
            ui.status(
                status, tone=ui.Tone.WARNING if outcome and outcome.delivery == "failed" else inspection.condition.tone
            ),
            ui.bullets(*facts, key="facts", group_size=PAGE_SIZE),
            ui.choices(
                *(ui.choice(name, key=name) for name in views),
                key="view",
                selection=(self.view,),
                on_change=self._change_view,
            ),
            bool(choices)
            and not self.control
            and ui.choices(
                *choices,
                key="tree",
                placeholder="Inspect a component or control",
                on_change=partial(self._open_component, tuple(children), tuple(selected.controls)),
            ).windowed(),
            ui.action_row(*actions),
        )

    def _raw(self, root: squid_ui.ext.discord.MessageRoot) -> Sequence[ui.Conditional[ui.LayoutNode]]:
        detail = self._devtools_runtime.inspect_root(root.id)
        histories = (
            "\n".join(
                f"{history.name}: undo={len(history.undo)} redo={len(history.redo)} limit={history.limit}"
                for history in detail.histories
            )
            or "(none)"
        )
        sections = (
            ("Middleware", dump(detail.middleware)),
            ("Observed", dump(detail.observed)),
            ("Followed", dump(detail.followed)),
            ("History", histories),
            ("Plan", plan_text(detail.snapshot)),
            ("Handlers", "\n".join(detail.snapshot.handler_keys)),
            ("Preparation", dump_lines(preparation(root))),
            ("Component state", dump(component_state(root))),
            ("Reactivity", dump_lines(reactivity(root))),
            ("Presentation", dump(presentation_state(root.presentation))),
        )
        body = "\n\n".join(f"{title}\n{content}" for title, content in sections)
        asset = scene_attachment(detail.snapshot)
        return (
            ui.note("Everything the runtime retains for this message, as the code names it."),
            diagnostic_section(f"Raw details · {root.id}", body, key="runtime-detail"),
            asset is not None
            and ui.download(asset, label="Download scene", key="scene", description="Committed scene protocol JSON"),
            self._controls(back=True),
        )

    def _sessions(self, snapshot: OperationalSnapshot) -> Sequence[ui.Conditional[ui.LayoutNode]]:
        notice = None
        if self.session_id is not None:
            session = next((item for item in snapshot.sessions if item.id == self.session_id), None)
            if session is not None:
                return self._session(session)
            notice = ui.status(ui.md(t"Session `{self.session_id}` has closed."), tone=ui.Tone.WARNING)
        rows = [
            ui.md(t"`{session.key}` · {plural(len(session.message_roots), 'message')} · {members(session)} members")
            for session in snapshot.sessions
        ]
        choices = [
            ui.choice(session.key[:100], key=session.id, description=session.id) for session in snapshot.sessions
        ]
        return (
            notice,
            ui.note("A session groups the messages that share one piece of state, such as an editor and its preview."),
            ui.section(
                self._picker(rows, choices, key="sessions", on_change=self._open_session, placeholder="Open a session")
                if rows
                else ui.paragraph("No live sessions."),
                title=ui.heading(f"Live sessions · {len(rows)}"),
            ),
            self._controls(back=True),
        )

    def _session(self, session: SessionInspection) -> Sequence[ui.Conditional[ui.LayoutNode]]:
        roots = [squid_ui.ext.discord.live.find(root_id) for root_id in session.message_roots]
        live = [root for root in roots if root is not None]
        facts = [
            ui.plain(t"Opened {ui.text.timestamp_text(session.opened_at)}"),
            ui.plain(t"Started by {ui.mention(session.actor_id)}") if session.actor_id is not None else "",
            f"Members: {members(session)}",
            "Saved across restarts" if session.durable else "Lost on restart",
        ]
        rows = [
            ui.md(t"**{type(root.component).__name__}** `{root.id}` · {Condition.of(root.snapshot()).word}")
            for root in live
        ]
        choices = [ui.choice(type(root.component).__name__, key=root.id, description=root.id) for root in live]
        actions: list[ui.semantic.Action] = []
        if self._devtools_runtime.policy.permits(DevToolsAction.CLOSE_SESSION):
            if self.confirming_session == session.id:
                actions = [
                    ui.action("Confirm close", self._confirm_close_session, key="confirm-close"),
                    ui.action("Cancel", self._cancel_close_session, key="cancel-close"),
                ]
            else:
                actions = [ui.action("Close session", self._request_close_session, key="close-session")]
        return (
            ui.section(
                ui.bullets(*facts, key="session-facts"),
                ui.section(
                    self._picker(
                        rows,
                        choices,
                        key="session-roots",
                        on_change=self._open_root,
                        placeholder="Inspect a message",
                    )
                    if rows
                    else ui.paragraph("It has no live messages."),
                    title=ui.heading("Messages"),
                ),
                title=ui.heading(f"Session {session.key}"),
            ),
            self.confirming_session == session.id and ui.note("Closing finishes every message in the session."),
            bool(actions) and ui.actions(*actions, key="session-actions", overflow="menu"),
            self._controls(back=True),
        )

    def _queues(self, snapshot: OperationalSnapshot) -> Sequence[ui.Conditional[ui.LayoutNode]]:
        topics = () if snapshot.topics is None else snapshot.topics.topics
        rows = [
            ui.md(
                t"`{topic.topic}` · {plural(topic.subscribers, 'listener')} · {topic.queued} waiting · {topic.in_flight} delivering"
            )
            for topic in topics
        ]
        return (
            ui.section(
                ui.bullets(scheduler_summary(snapshot.scheduler), topic_summary(snapshot.topics), key="queues"),
                bool(rows) and ui.bullets(*rows, key="topics", group_size=PAGE_SIZE),
                title=ui.heading("Queues"),
            ),
            self._devtools_runtime.policy.permits(DevToolsAction.WAIT_IDLE)
            and ui.actions(
                ui.action("Wait until idle", self._wait_idle, key="wait-idle"), key="queue-actions", overflow="menu"
            ),
            self._controls(back=True),
        )

    def _profile(self, snapshot: OperationalSnapshot) -> Sequence[ui.Conditional[ui.LayoutNode]]:
        health = snapshot.profiler.health
        retained = (
            *snapshot.profiler.recent,
            *snapshot.profiler.slow,
            *snapshot.profiler.failed,
            *snapshot.profiler.deadline_misses,
        )
        traces = sorted(
            {trace.trace_id: trace for trace in retained}.values(), key=lambda trace: trace.started, reverse=True
        )
        return (
            ui.section(
                ui.bullets(
                    f"Running now: {health.active}",
                    f"Kept for inspection: {health.retained_recent} recent, {health.retained_slow} slow, "
                    f"{health.retained_failed} failed, {health.retained_deadline_misses} past their deadline",
                    key="profile",
                ),
                title=ui.heading("Performance"),
            ),
            ui.section(
                ui.bullets(*map(trace_summary, traces), key="traces", group_size=PAGE_SIZE)
                if traces
                else ui.paragraph("Nothing has been recorded yet."),
                title=ui.heading("Latest operations"),
            ),
            self._devtools_runtime.policy.permits(DevToolsAction.CLEAR_PROFILE)
            and ui.actions(
                ui.action("Clear", self._clear_profile, key="clear-profile"), key="profile-actions", overflow="menu"
            ),
            self._controls(back=True),
        )

    def _persistence(self, snapshot: OperationalSnapshot) -> Sequence[ui.Conditional[ui.LayoutNode]]:
        durable = snapshot.durable
        record_nodes: list[ui.LayoutNode] = []
        if durable is None:
            body: ui.LayoutNode = ui.paragraph("Sessions are not saved across restarts in this process.")
        else:
            body = ui.bullets(
                durable_summary(durable),
                f"Recovery: {recovery_summary(durable.last_recovery)}.",
                key="persistence",
            )
            record_state = self.persistence_records.status
            previous = (
                record_state.previous if isinstance(record_state, ui.resources.Pending | ui.resources.Failed) else None
            )
            if isinstance(record_state, ui.resources.Ready):
                records = record_state.value
            elif previous is not None:
                records = previous.value
            else:
                records = ()
            if isinstance(record_state, ui.resources.Pending) and previous is None:
                record_nodes.append(ui.status("Loading persisted records."))
            elif isinstance(record_state, ui.resources.Failed) and previous is None:
                record_nodes.append(ui.status(f"Record load failed: {record_state.error}", tone=ui.Tone.WARNING))
            else:
                rows = [
                    ui.md(
                        t"`{record.key}` · {record.scope} · snapshot {record.snapshot_bytes} chars, record {record.record_bytes} chars"
                    )
                    for record in records
                ]
                record_nodes.append(
                    ui.section(
                        self._records(records, rows) if rows else ui.paragraph("No persisted records."),
                        title=ui.heading("Persisted records"),
                    )
                )
        nodes: list[ui.Conditional[ui.LayoutNode]] = [
            ui.section(body, title=ui.heading("Saved sessions")),
            *record_nodes,
        ]
        actions: list[ui.semantic.Action] = []
        if durable is not None and self._devtools_runtime.policy.permits(DevToolsAction.FLUSH_PERSISTENCE):
            actions.append(ui.action("Save now", self._flush_persistence, key="flush"))
        if durable is not None and self._devtools_runtime.policy.permits(DevToolsAction.RECOVER_PERSISTENCE):
            if self.confirming_action == DevToolsAction.RECOVER_PERSISTENCE:
                actions.extend(
                    (
                        ui.action("Confirm recovery", self._confirm_recovery, key="confirm-recovery"),
                        ui.action("Cancel", self._cancel_action, key="cancel-recovery"),
                    )
                )
            else:
                actions.append(ui.action("Restore saved sessions", self._request_recovery, key="recover"))
        if (
            durable is not None
            and self.selected_records
            and self._devtools_runtime.policy.permits(DevToolsAction.PURGE_PERSISTENCE)
        ):
            if self.confirming_action == DevToolsAction.PURGE_PERSISTENCE:
                actions.extend(
                    (
                        ui.action("Confirm purge", self._confirm_purge, key="confirm-purge"),
                        ui.action("Cancel", self._cancel_action, key="cancel-purge"),
                    )
                )
            else:
                actions.append(ui.action("Purge selected", self._request_purge, key="purge"))
        if actions:
            nodes.append(ui.actions(*actions, key="persistence-actions", overflow="menu"))
        return (*nodes, self._controls(back=True))

    def _records(self, records: Sequence[DurableRecordInspection], rows: Sequence[ui.TextLike]) -> ui.LayoutNode:
        """Page the persisted records, with a multi-select under each page when purging is enabled."""
        if not self._devtools_runtime.policy.permits(DevToolsAction.PURGE_PERSISTENCE):
            return ui.bullets(*rows, key="records", group_size=PAGE_SIZE)
        groups = []
        for start in range(0, len(records), PAGE_SIZE):
            shown = records[start : start + PAGE_SIZE]
            keys = frozenset(record.key for record in shown)
            groups.append(
                ui.stack(
                    ui.bullets(*rows[start : start + PAGE_SIZE], key=f"records-{start}"),
                    ui.choices(
                        *(ui.choice(record.key, key=record.key, description=record.scope[:100]) for record in shown),
                        key=f"records-pick-{start}",
                        selection=tuple(key for key in self.selected_records if key in keys),
                        on_change=partial(self._select_records, keys),
                        minimum=0,
                        maximum=len(shown),
                        placeholder="Select records to purge",
                    ),
                ).unbreakable()
            )
        return ui.paginated(*groups, key="records", page_size=1)

    def _routes(self) -> Sequence[ui.Conditional[ui.LayoutNode]]:
        if self._client is None:
            body = "Route inspection is unavailable because no Discord client was supplied."
        else:
            from squid_ui.ext.discord.lifetime import Lifetime
            from squid_ui.ext.discord.routing import routers

            lines: list[str] = []
            runtime = Lifetime.installations.get(self._client)
            if runtime is not None and (ui_router := runtime.routes) is not None:
                lines.append("UI endpoints:")
                for endpoint in ui_router.endpoints():
                    handler = endpoint.function
                    lines.append(f"  {endpoint.path} -> {handler.__module__}.{handler.__qualname__}")
            for index, router in enumerate(routers(self._client), start=1):
                lines.append(f"router {index}: {type(router).__module__}.{type(router).__qualname__}")
                for route in router.describe():
                    group = route.group_prefix or "ungrouped"
                    lines.append(
                        f"  {route.component.value:6} {route.format} [{group}] -> "
                        f"{route.handler_module}.{route.handler_qualname}"
                    )
                    if route.aliases:
                        lines.append(f"         aliases: {', '.join(route.aliases)}")
                    if route.middleware:
                        lines.append(f"         middleware: {' -> '.join(route.middleware)}")
            body = "No routers are installed on this client." if not lines else "\n".join(lines)
        return (diagnostic_section("Routed controls", body, key="routes"), self._controls(back=True))

    def _activity(self, snapshot: OperationalSnapshot) -> Sequence[ui.Conditional[ui.LayoutNode]]:
        events = () if self._action_ledger is None else self._action_ledger.events[::-1]
        retained = (
            *snapshot.profiler.recent,
            *snapshot.profiler.slow,
            *snapshot.profiler.failed,
            *snapshot.profiler.deadline_misses,
        )
        dispatches = sorted(
            {
                trace.trace_id: trace for trace in retained if trace.operation.value in {"dispatch", "route_dispatch"}
            }.values(),
            key=lambda trace: trace.started,
            reverse=True,
        )
        return (
            ui.note("Newest first."),
            ui.section(
                ui.bullets(*map(event_summary, events), key="events", group_size=PAGE_SIZE)
                if events
                else ui.paragraph("No actions recorded yet."),
                title=ui.heading("What actions did"),
            ),
            ui.section(
                ui.bullets(*map(trace_summary, dispatches), key="dispatches", group_size=PAGE_SIZE)
                if dispatches
                else ui.paragraph("No presses or commands recorded yet."),
                title=ui.heading("Presses and commands"),
            ),
            self._controls(back=True),
        )

    def _picker(
        self,
        rows: Sequence[ui.TextLike],
        choices: Sequence[ui.semantic.Choice],
        *,
        key: str,
        on_change: Callable[[ui.ChoiceEvent], Awaitable[None]],
        placeholder: str | None = None,
    ) -> ui.LayoutNode:
        """Page a list with a picker under each page that offers that page's rows."""
        listing = ui.bullets(
            *(ui.bullet(row, key=choice.key) for row, choice in zip(rows, choices, strict=True)),
            key=f"{key}-rows",
            page_size=PAGE_SIZE,
        )
        return ui.choices(*choices, key=key, placeholder=placeholder, on_change=on_change).windowed(listing)

    def _section_choices(self) -> ui.LayoutNode:
        return ui.choices(
            ui.choice("Overview", key="runtime"),
            ui.choice("Sessions", key="sessions"),
            ui.choice("Routes", key="routes"),
            ui.choice("Queues", key="queues"),
            ui.choice("Performance", key="profile"),
            ui.choice("Saved sessions", key="persistence"),
            key="section",
            selection=(self.section,),
            on_change=self._select_section,
        )

    def _controls(self, *, back: bool = False) -> ui.semantic.Actions:
        controls: list[ui.semantic.Action] = [
            ui.action("Refresh", self._refresh, key="refresh", emphasis=ui.semantic.Emphasis.SUBTLE)
        ]
        if back:
            controls.append(ui.action("Back", self._back, key="back"))
        return ui.actions(*controls, key="controls", overflow="menu")

    async def _open_section(self, section: DevToolsSection, event: ui.ActionEvent) -> None:
        self.section = section
        self._leave_section()

    async def _select_section(self, event: ui.ChoiceEvent) -> None:
        self.section = event.selected[0]
        self._leave_section()

    def _leave_section(self) -> None:
        self.notice = None
        self.message_root_id = None
        self.component_trail = ()
        self.view = "Summary"
        self.control = None
        self.exporting = False
        self.showing_raw = False
        self.session_id = None
        self.confirming_session = None
        self.selected_records = ()
        self.confirming_action = None

    async def _open_root(self, event: ui.ChoiceEvent) -> None:
        self.notice = None
        self.message_root_id = event.selected[0]

    async def _change_view(self, event: ui.ChoiceEvent) -> None:
        if event.selected[0] == "Details":
            self.showing_raw = True
        else:
            self.view = event.selected[0]

    async def _export(self, event: ui.ActionEvent) -> None:
        self.exporting = True

    async def _open_component(
        self, children: tuple[ComponentPath, ...], controls: tuple[str, ...], event: ui.ChoiceEvent
    ) -> None:
        self.notice = None
        kind, _, target = event.selected[0].partition("-")
        if kind == "action":
            self.control = controls[int(target)]
        else:
            self.component_trail = (*self.component_trail, children[int(target)])

    async def _open_session(self, event: ui.ChoiceEvent) -> None:
        self.notice = None
        self.session_id = event.selected[0]

    async def _select_records(self, shown: frozenset[str], event: ui.ChoiceEvent) -> None:
        """Replace the selection on one page, keeping records selected on other pages."""
        self.selected_records = (*(key for key in self.selected_records if key not in shown), *event.selected)
        self.confirming_action = None

    async def _request_close_session(self, event: ui.ActionEvent) -> None:
        self.confirming_session = self.session_id

    async def _cancel_close_session(self, event: ui.ActionEvent) -> None:
        self.confirming_session = None

    async def _confirm_close_session(self, event: ui.ActionEvent) -> None:
        session_id = self.session_id
        if session_id is None:
            return

        async def close() -> None:
            try:
                await self._devtools_runtime.close_session(session_id, confirmed=True)
            except Exception as error:
                with transaction():
                    self.notice = f"Close failed: {type(error).__name__}: {error}"
                raise
            else:
                with transaction():
                    self.notice = ui.md(t"Session `{session_id}` closed.")
                    self.session_id = None

        self.confirming_session = None
        event.on_success(close, name="Close session from devtools")

    def _run_operation(
        self,
        event: ui.ActionEvent,
        operation: Callable[[], Awaitable[str]],
        *,
        name: str,
    ) -> None:
        async def run() -> None:
            try:
                detail = await operation()
            except Exception as error:
                with transaction():
                    self.notice = f"{name} failed: {type(error).__name__}: {error}"
                raise
            else:
                with transaction():
                    self.notice = detail
                    self.revision += 1

        event.on_success(run, name=f"{name} from devtools")

    async def _refresh_selected_root(self, event: ui.ActionEvent) -> None:
        message_root_id = self.message_root_id
        if message_root_id is None:
            return

        async def refresh() -> str:
            return (await self._devtools_runtime.refresh_root(message_root_id)).detail

        self._run_operation(event, refresh, name="Refresh")

    async def _wait_idle(self, event: ui.ActionEvent) -> None:
        async def wait() -> str:
            return (await self._devtools_runtime.wait_idle()).detail

        self._run_operation(event, wait, name="Wait")

    async def _clear_profile(self, event: ui.ActionEvent) -> None:
        async def clear() -> str:
            return self._devtools_runtime.clear_profile().detail

        self._run_operation(event, clear, name="Clear")

    async def _flush_persistence(self, event: ui.ActionEvent) -> None:
        async def flush() -> str:
            return (await self._devtools_runtime.flush_persistence()).detail

        self._run_operation(event, flush, name="Flush")

    async def _request_recovery(self, event: ui.ActionEvent) -> None:
        del event
        self.confirming_action = DevToolsAction.RECOVER_PERSISTENCE

    async def _cancel_action(self, event: ui.ActionEvent) -> None:
        del event
        self.confirming_action = None

    async def _confirm_recovery(self, event: ui.ActionEvent) -> None:
        async def recover() -> str:
            return (await self._devtools_runtime.recover_persistence(confirmed=True)).detail

        self.confirming_action = None
        self._run_operation(event, recover, name="Recovery")

    async def _request_purge(self, event: ui.ActionEvent) -> None:
        self.confirming_action = DevToolsAction.PURGE_PERSISTENCE

    async def _confirm_purge(self, event: ui.ActionEvent) -> None:
        record_keys = self.selected_records

        async def purge() -> str:
            results = await self._devtools_runtime.purge_persistence(record_keys, confirmed=True)
            with transaction():
                self.selected_records = ()
            await self.persistence_records.reload()
            return f"Persistence purge completed; deleted={sum(result.deleted for result in results)}."

        self.confirming_action = None
        self._run_operation(event, purge, name="Purge")

    async def _back(self, event: ui.ActionEvent) -> None:
        self.notice = None
        if self.exporting:
            self.exporting = False
        elif self.showing_raw:
            self.showing_raw = False
        elif self.control is not None:
            self.control = None
        elif self.component_trail:
            self.component_trail = self.component_trail[:-1]
        elif self.message_root_id is not None:
            self.message_root_id = None
            self.view = "Summary"
        elif self.session_id is not None:
            self.session_id = None
            self.confirming_session = None
        else:
            self.section = (
                DevToolsSection.OVERVIEW
                if self.section in (DevToolsSection.RUNTIME, DevToolsSection.ACTIVITY)
                else DevToolsSection.RUNTIME
            )
            self._leave_section()

    async def _refresh(self, event: ui.ActionEvent) -> None:
        del event
        if self.section == DevToolsSection.PERSISTENCE and self._devtools_runtime.durable is not None:
            await self.persistence_records.reload()
        self.revision += 1
