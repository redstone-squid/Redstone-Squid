"""Discord dashboards for live message roots and operational diagnostics.

The host authorizes access before opening a dashboard. Labels remain untranslated
because the panels primarily display Python identifiers and diagnostic event codes.
"""

from collections.abc import Awaitable, Callable, Sequence
from enum import StrEnum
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
    members,
    operational_attachment,
    plan_text,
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
)

PAGE_SIZE = 8
"""Rows per page in every list, so each page's picker offers exactly the rows shown."""


class DevToolsSection(StrEnum):
    """Stable deep-link targets in the operational dashboard."""

    OVERVIEW = "overview"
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
    component_trail: tuple[str, ...] = ui.state(())
    """Component paths opened in the selected message root; Back returns along them."""
    showing_raw: bool = ui.state(False)
    confirming_session: str | None = ui.state(None)
    confirming_action: str | None = ui.state(None)
    selected_records: tuple[str, ...] = ui.state(())
    list_page: int = ui.state(0)
    """The page of whichever list is showing. Opening anything else starts it over."""
    page_stack: tuple[int, ...] = ui.state(())
    """The pages of the lists that Back returns to, innermost last."""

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

    @override
    def render(self) -> ui.DocumentLike:
        snapshot = self._devtools_runtime.snapshot()
        if self.section == DevToolsSection.ROOTS:
            nodes = self._roots(snapshot)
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
        content = (self._section_choices(), *nodes)
        if self.notice is None:
            return content
        return (ui.status(self.notice, tone=ui.Tone.INFO), *content)

    def _overview(self, snapshot: OperationalSnapshot) -> Sequence[ui.Conditional[ui.LayoutNode]]:
        counts = [
            f"roots        {len(snapshot.message_roots)}",
            f"sessions     {len(snapshot.sessions)}",
            f"scheduler     {scheduler_summary(snapshot.scheduler)}",
            f"topics      {topic_summary(snapshot.topics)}",
            f"profile     {profile_summary(snapshot.profiler)}",
            f"persistence {durable_summary(snapshot.durable)}",
        ]
        return [
            ui.section(
                ui.code("\n".join(counts)),
                ui.download(
                    operational_attachment(snapshot),
                    label="Download snapshot",
                    key="operational-snapshot",
                    description="Bounded JSON diagnostics from this refresh",
                ),
                title=ui.heading("Operational dashboard"),
            ),
            self._controls(),
        ]

    def _roots(self, snapshot: OperationalSnapshot) -> Sequence[ui.Conditional[ui.LayoutNode]]:
        notice = None
        if self.message_root_id is not None:
            message_root = squid_ui.ext.discord.live.find(self.message_root_id)
            if message_root is not None:
                inspection = RootInspection(message_root)
                if self.showing_raw:
                    return self._raw(message_root)
                if self.component_trail and self.component_trail[-1] in inspection.components:
                    return self._component(inspection, self.component_trail[-1])
                return self._root(inspection)
            notice = ui.status(ui.md(t"`{self.message_root_id}` has closed."), tone=ui.Tone.WARNING)

        # The dashboard is always mid-render while it lists itself, so it would read "behind".
        conditions = [
            "this dashboard"
            if (live := squid_ui.ext.discord.live.find(root.id)) is not None and live.component is self
            else Condition.of(root).word
            for root in snapshot.message_roots
        ]
        rows = [
            ui.md(
                t"**{root.component.rsplit('.', 1)[-1]}** `{root.id}` · {condition} · used {duration_text(root.idle)} ago"
            )
            for root, condition in zip(snapshot.message_roots, conditions, strict=True)
        ]
        choices = [
            ui.choice(root.component.rsplit(".", 1)[-1], key=root.id, description=f"{root.id} · {condition}")
            for root, condition in zip(snapshot.message_roots, conditions, strict=True)
        ]
        return (
            notice,
            ui.section(
                *self._picker(rows, choices, key="roots", on_change=self._open_root, placeholder="Inspect a message")
                if rows
                else (ui.paragraph("No bot messages are live."),),
                title=ui.heading(f"Live messages · {len(rows)}"),
            ),
            self._controls(back=True),
        )

    def _root(self, inspection: RootInspection) -> Sequence[ui.Conditional[ui.LayoutNode]]:
        controls = inspection.controls()
        paths = list(inspection.components)
        rows = [inspection.tree_row(path, controls) for path in paths]
        choices = [
            ui.choice(
                f"{'· ' * inspection.depth(path)}{inspection.name(path)}"[:100],
                key=path,
                description=path[:100],
            )
            for path in paths
        ]
        actions = [ui.action("Raw details", self._show_raw, key="raw")]
        if self._devtools_runtime.policy.permits(DevToolsAction.REFRESH_MOUNT):
            actions.append(ui.action("Redraw now", self._refresh_selected_root, key="refresh-root"))
        return (
            ui.status(inspection.condition.sentence, tone=inspection.condition.tone),
            ui.section(
                ui.paragraph(inspection.summary()),
                title=ui.heading(f"{inspection.name('$')} · {inspection.root.id}"),
            ),
            ui.section(
                *self._picker(
                    rows, choices, key="tree", on_change=self._open_component, placeholder="Open a component"
                ),
                title=ui.heading("Components"),
            ),
            ui.section(ui.bullets(*inspection.last_redraw(), key="redraw"), title=ui.heading("Last redraw")),
            ui.section(ui.bullets(*inspection.layout(), key="layout"), title=ui.heading("Layout")),
            ui.actions(*actions, key="root-actions", overflow="menu"),
            self._controls(back=True),
        )

    def _component(self, inspection: RootInspection, path: str) -> Sequence[ui.Conditional[ui.LayoutNode]]:
        controls = inspection.controls().get(path, [])
        loading = inspection.loading(path)
        children = inspection.children(path)
        parent = inspection.parent(path)
        controls_row = []
        if parent is not None:
            controls_row.append(ui.action(f"Up to {inspection.name(parent)}", self._open_parent, key="parent"))
        return (
            ui.section(
                ui.note(inspection.trail(path)),
                path not in inspection.visible and ui.status("Hidden: in the tree but not in the delivered message."),
                ui.section(ui.bullets(*inspection.state(path), key="state"), title=ui.heading("State")),
                ui.section(
                    ui.bullets(*controls, key="controls") if controls else ui.paragraph("No controls of its own."),
                    title=ui.heading("Controls"),
                ),
                ui.section(
                    ui.bullets(*inspection.last_redraw(path), loading or "", key="redraw"),
                    title=ui.heading("Last redraw"),
                ),
                title=ui.heading(f"{inspection.name(path)} · {inspection.label(path)}"),
            ),
            bool(children)
            and ui.section(
                *self._picker(
                    [inspection.tree_row(child, inspection.controls()) for child in children],
                    [ui.choice(inspection.name(child)[:100], key=child, description=child[:100]) for child in children],
                    key="children",
                    on_change=self._open_component,
                    placeholder="Open a child",
                ),
                title=ui.heading("Children"),
            ),
            bool(controls_row) and ui.action_row(*controls_row),
            self._controls(back=True),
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
        if self.session_id is not None:
            session = next((item for item in snapshot.sessions if item.id == self.session_id), None)
            if session is not None:
                detail_nodes: list[ui.LayoutNode] = [
                    ui.section(
                        ui.bullets(
                            ui.md(t"**Id**\n`{session.id}`"),
                            ui.md(t"**Key**\n`{session.key}`"),
                            ui.md(t"**Actor**\n{session.actor_id if session.actor_id is not None else 'none'}"),
                            ui.md(t"**Members**\n{members(session)}"),
                            ui.md(t"**Mounts**\n{dump(session.message_roots)}"),
                            key="session_detail",
                        ),
                        title=ui.heading(f"Session {session.id}"),
                    ),
                ]
                if self._devtools_runtime.policy.permits(DevToolsAction.CLOSE_SESSION):
                    confirmation = (
                        ui.actions(
                            ui.action("Confirm close", self._confirm_close_session, key="confirm-close"),
                            ui.action("Cancel", self._cancel_close_session, key="cancel-close"),
                            key="confirmation",
                            overflow="menu",
                        )
                        if self.confirming_session == session.id
                        else ui.actions(
                            ui.action("Close session", self._request_close_session, key="close-session"),
                            key="session-actions",
                            overflow="menu",
                        )
                    )
                    detail_nodes.append(confirmation)
                return (*detail_nodes, self._controls(back=True))
            notice = ui.md(t"Session `{self.session_id}` is no longer live.")
        else:
            notice = None

        rows = [
            ui.md(
                t"`{session.id}` · key `{session.key}` · roots={len(session.message_roots)} · members={members(session)}"
            )
            for session in snapshot.sessions
        ]
        choices = [
            ui.choice(session.key[:100], key=session.id, description=session.id) for session in snapshot.sessions
        ]
        nodes: list[ui.LayoutNode] = [
            ui.section(
                *self._picker(rows, choices, key="sessions", on_change=self._open_session)
                if rows
                else (ui.paragraph("No live sessions."),),
                title=ui.heading("Live sessions"),
            ),
        ]
        if notice is not None:
            nodes.insert(0, ui.status(notice, tone=ui.Tone.WARNING))
        return (*nodes, self._controls(back=True))

    def _queues(self, snapshot: OperationalSnapshot) -> Sequence[ui.Conditional[ui.LayoutNode]]:
        lines = [
            f"scheduler  {scheduler_summary(snapshot.scheduler)}",
            f"topics   {topic_summary(snapshot.topics)}",
        ]
        if snapshot.topics is not None:
            lines.extend(
                f"  {topic.topic} subscribers={topic.subscribers} queued={topic.queued} in_flight={topic.in_flight}"
                for topic in snapshot.topics.topics
            )
        nodes: list[ui.LayoutNode] = [diagnostic_section("Queues and subscribers", "\n".join(lines), key="queues")]
        if self._devtools_runtime.policy.permits(DevToolsAction.WAIT_IDLE):
            nodes.append(
                ui.actions(
                    ui.action("Wait for idle", self._wait_idle, key="wait-idle"), key="queue-actions", overflow="menu"
                )
            )
        return (*nodes, self._controls(back=True))

    def _profile(self, snapshot: OperationalSnapshot) -> Sequence[ui.Conditional[ui.LayoutNode]]:
        health = snapshot.profiler.health
        lines = [
            f"process  {snapshot.profiler.process_id}",
            f"active   {health.active}",
            f"recent   {health.retained_recent}",
            f"slow     {health.retained_slow}",
            f"failed   {health.retained_failed}",
            f"deadline {health.retained_deadline_misses}",
        ]
        retained = (
            *snapshot.profiler.recent,
            *snapshot.profiler.slow,
            *snapshot.profiler.failed,
            *snapshot.profiler.deadline_misses,
        )
        traces = sorted({trace.trace_id: trace for trace in retained}.values(), key=lambda trace: trace.started)[-12:]
        nodes: list[ui.LayoutNode] = [
            ui.section(ui.code("\n".join(lines)), title=ui.heading("Profiler")),
            diagnostic_section(
                "Recent traces",
                "\n".join(trace_summary(trace) for trace in traces) or "No retained traces.",
                key="traces",
            ),
        ]
        if self._devtools_runtime.policy.permits(DevToolsAction.CLEAR_PROFILE):
            nodes.append(
                ui.actions(
                    ui.action("Clear profile", self._clear_profile, key="clear-profile"),
                    key="profile-actions",
                    overflow="menu",
                )
            )
        return (*nodes, self._controls(back=True))

    def _persistence(self, snapshot: OperationalSnapshot) -> Sequence[ui.Conditional[ui.LayoutNode]]:
        durable = snapshot.durable
        record_nodes: list[ui.LayoutNode] = []
        if durable is None:
            body = "No durable session runtime is configured."
        else:
            body = "\n".join(
                (
                    f"running  {durable.running}",
                    f"active   {len(durable.active)}",
                    f"dirty    {len(durable.dirty)}",
                    f"recovery {recovery_summary(durable.last_recovery)}",
                )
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
                purgeable = self._devtools_runtime.policy.permits(DevToolsAction.PURGE_PERSISTENCE)
                record_nodes.append(
                    ui.section(
                        *self._picker(
                            rows,
                            [ui.choice(record.key, key=record.key, description=record.scope) for record in records],
                            key="records",
                            on_change=self._select_records,
                            selection=self.selected_records,
                            placeholder="Select records to purge",
                        )
                        if purgeable
                        else (ui.bullets(*rows, key="records", group_size=PAGE_SIZE),)
                        if rows
                        else (ui.paragraph("No persisted records."),),
                        title=ui.heading("Persisted records"),
                    )
                )
        nodes: list[ui.LayoutNode] = [ui.section(ui.code(body), title=ui.heading("Persistence")), *record_nodes]
        actions: list[ui.semantic.Action] = []
        if durable is not None and self._devtools_runtime.policy.permits(DevToolsAction.FLUSH_PERSISTENCE):
            actions.append(ui.action("Flush", self._flush_persistence, key="flush"))
        if durable is not None and self._devtools_runtime.policy.permits(DevToolsAction.RECOVER_PERSISTENCE):
            if self.confirming_action == DevToolsAction.RECOVER_PERSISTENCE:
                actions.extend(
                    (
                        ui.action("Confirm recovery", self._confirm_recovery, key="confirm-recovery"),
                        ui.action("Cancel", self._cancel_action, key="cancel-recovery"),
                    )
                )
            else:
                actions.append(ui.action("Recover", self._request_recovery, key="recover"))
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
        events = () if self._action_ledger is None else self._action_ledger.events[-20:]
        event_text = "No retained causal events." if not events else "\n".join(event_summary(event) for event in events)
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
        )[-20:]
        timeline = (
            "No retained dispatches." if not dispatches else "\n".join(trace_summary(trace) for trace in dispatches)
        )
        return (
            diagnostic_section(
                "Activity", f"Action results\n{event_text}\n\nDispatch timeline\n{timeline}", key="activity"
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
        selection: tuple[str, ...] | None = None,
        placeholder: str | None = None,
    ) -> tuple[ui.LayoutNode, ...]:
        """Page a list with a picker that offers the rows on the current page.

        With ``selection`` the picker selects several rows, and the selection keeps rows
        from other pages.
        """
        page = min(self.list_page, (len(rows) - 1) // PAGE_SIZE)
        shown = choices[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]
        picker = ui.choices(
            *shown,
            # A fresh key per page, so a page never shows another page's pick.
            key=f"{key}-pick-{page}",
            selection=None if selection is None else tuple(key for key in selection if key in {c.key for c in shown}),
            on_change=on_change,
            minimum=0 if selection is not None else 1,
            maximum=len(shown) if selection is not None else 1,
            placeholder=placeholder,
        )
        return (ui.bullets(*rows, key=key, group_size=PAGE_SIZE, page=page, on_change=self._turn_page), picker)

    async def _turn_page(self, event: ui.PageEvent) -> None:
        self.list_page = event.page

    def _section_choices(self) -> ui.LayoutNode:
        return ui.choices(
            ui.choice("Overview", key="overview"),
            ui.choice("Roots", key="roots"),
            ui.choice("Sessions", key="sessions"),
            ui.choice("Routes", key="routes"),
            ui.choice("Activity", key="activity"),
            ui.choice("Queues", key="queues"),
            ui.choice("Profiler", key="profile"),
            ui.choice("Persistence", key="persistence"),
            key="section",
            selection=(self.section,),
            on_change=self._select_section,
        )

    def _controls(self, *, back: bool = False) -> ui.semantic.Actions:
        controls: list[ui.semantic.Action] = []
        if back:
            controls.append(ui.action("Back", self._back, key="back"))
        controls.append(ui.action("Refresh", self._refresh, key="refresh", emphasis=ui.semantic.Emphasis.SUBTLE))
        return ui.actions(*controls, key="controls", overflow="menu")

    async def _select_section(self, event: ui.ChoiceEvent) -> None:
        self.section = event.selected[0]
        self._leave_section()

    def _leave_section(self) -> None:
        self.notice = None
        self.message_root_id = None
        self.component_trail = ()
        self.showing_raw = False
        self.session_id = None
        self.confirming_session = None
        self.selected_records = ()
        self.confirming_action = None
        self.list_page = 0
        self.page_stack = ()

    def _descend(self) -> None:
        """Remember the current list page before opening one of its rows."""
        self.notice = None
        self.page_stack = (*self.page_stack, self.list_page)
        self.list_page = 0

    def _ascend(self) -> None:
        self.notice = None
        *rest, self.list_page = self.page_stack or (0,)
        self.page_stack = tuple(rest)

    async def _open_root(self, event: ui.ChoiceEvent) -> None:
        self._descend()
        self.message_root_id = event.selected[0]

    async def _open_component(self, event: ui.ChoiceEvent) -> None:
        self._descend()
        self.component_trail = (*self.component_trail, event.selected[0])

    async def _open_parent(self, event: ui.ActionEvent) -> None:
        if self.component_trail and (parent := RootInspection.parent(self.component_trail[-1])) is not None:
            self._descend()
            self.component_trail = (*self.component_trail, parent)

    async def _show_raw(self, event: ui.ActionEvent) -> None:
        self._descend()
        self.showing_raw = True

    async def _open_session(self, event: ui.ChoiceEvent) -> None:
        self._descend()
        self.session_id = event.selected[0]

    async def _select_records(self, event: ui.ChoiceEvent) -> None:
        start = self.list_page * PAGE_SIZE
        status = self.persistence_records.status
        records = status.value if isinstance(status, ui.resources.Ready) else ()
        shown = {record.key for record in records[start : start + PAGE_SIZE]}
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
        if self.showing_raw:
            self.showing_raw = False
        elif self.component_trail:
            self.component_trail = self.component_trail[:-1]
        elif self.message_root_id is not None or self.session_id is not None:
            self.message_root_id = None
            self.session_id = None
            self.confirming_session = None
        else:
            self.section = DevToolsSection.OVERVIEW
            self._leave_section()
            return
        self._ascend()

    async def _refresh(self, event: ui.ActionEvent) -> None:
        del event
        if self.section == DevToolsSection.PERSISTENCE and self._devtools_runtime.durable is not None:
            await self.persistence_records.reload()
        self.revision += 1
