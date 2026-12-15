"""Discord dashboards for live message roots and operational diagnostics.

The host authorizes access before opening a dashboard. Labels remain untranslated
because the panels primarily display Python identifiers and diagnostic event codes.
"""

from collections.abc import Awaitable, Callable, Hashable, Iterable, Sequence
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
    component_state,
    diagnostic_section,
    dump,
    dump_lines,
    durable_summary,
    duration_text,
    event_summary,
    expiry,
    flags,
    members,
    operational_attachment,
    plan_text,
    preparation,
    presentation_state,
    profile_summary,
    reactivity,
    recovery_summary,
    root_summary,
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
from squid_ui.ext.discord.messages.contracts import MessageRootSnapshot
from squid_ui.ext.discord.queries import query
from squid_ui.selectors import SelectorSyntaxError

SESSION_SECONDS = 300
"""Short-lived on purpose: an inspector left open is one more message root in its own list."""

_SELECT_LIMIT = 25
"""Discord's option cap. The list itself pages; the picker offers the newest of them."""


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


class MessageRootInspector(ui.Component):
    """Inspect current roots and one selected root, rereading process state each render.

    The Refresh action invalidates the panel so finished roots disappear on its next render.
    """

    focus: str | None = ui.state(None)
    revision: int = ui.state(0)
    """Bumped by Refresh. A handler that changes nothing leaves the message root clean and the
    message stale, so re-reading the world has to be a state change like any other."""

    own_id: str | None = ui.state(None)
    """This panel's own message root id, set by the cog once the message root exists — it is in the list
    like everything else, and unlabelled it reads as a mystery session."""

    def __init__(self, *, focus: str | None = None, manager: squid_ui.ext.discord.SessionManager | None = None) -> None:
        self.focus = focus
        self._manager = manager

    @override
    def render(self) -> Sequence[ui.LayoutNode]:
        # Both are explicit invalidation tokens for process state that is not itself
        # reactive. Observe them even when an empty manager makes their usual branches
        # unreachable, otherwise a cached empty list cannot be refreshed.
        _ = self.revision, self.own_id
        message_roots = squid_ui.ext.discord.live.message_roots()
        if self.focus is not None:
            target = squid_ui.ext.discord.live.find(self.focus)
            if target is not None:
                return self._detail(target.snapshot(), target)
        return self._list(message_roots)

    # --- List ---------------------------------------------------------------------------

    def _list(self, message_roots: Sequence[squid_ui.ext.discord.MessageRoot]) -> Sequence[ui.LayoutNode]:
        # Newest first: the session someone is asking about is almost always the one they
        # just opened.
        snapshots = sorted(
            (message_root.snapshot() for message_root in message_roots), key=lambda snapshot: snapshot.age
        )
        missing = self.focus is not None
        body: ui.LayoutNode
        if snapshots:
            body = ui.bullets(*(self._row(snapshot) for snapshot in snapshots), key="roots", page_size=8)
        else:
            body = ui.paragraph("Nothing is mounted. Open a panel and run this again.")

        nodes: list[ui.LayoutNode] = [ui.section(body, title=ui.heading(f"Message roots — {len(snapshots)}"))]
        if missing:
            nodes.insert(0, ui.status(ui.md(t"MessageRoot `{self.focus}` is no longer live."), tone=ui.Tone.WARNING))
        if snapshots:
            nodes.append(
                ui.choices(
                    *(
                        ui.choice(
                            f"{snapshot.id} — {snapshot.component.rsplit('.', 1)[-1]}",
                            key=snapshot.id,
                            description=f"gen {snapshot.generation} · idle {duration_text(snapshot.idle)} · {expiry(snapshot)}",
                        )
                        for snapshot in snapshots[:_SELECT_LIMIT]
                    ),
                    key="open",
                    on_change=self._open,
                )
            )
        nodes.append(self._controls(back=False))
        return nodes

    def _row(self, snapshot: MessageRootSnapshot) -> ui.TextLike:
        mine = ui.md(" *(this panel)*") if snapshot.id == self.own_id else ""
        key = self._session_key(snapshot.id)
        session = "" if key is None else ui.md(t" · session `{key!r}`")
        location = (
            "" if snapshot.address is None else ui.text.Text(t" · {ui.text_link('jump', snapshot.address.jump_url)}")
        )
        return ui.md(
            t"`{snapshot.id}` **{snapshot.component.rsplit('.', 1)[-1]}**{mine}\n"
            t"gen {snapshot.generation} · {flags(snapshot)} · age {duration_text(snapshot.age)}"
            t" · idle {duration_text(snapshot.idle)} · {expiry(snapshot)}{session}{location}"
        )

    def _session_key(self, message_root_id: str) -> Hashable | None:
        if self._manager is None:
            return None
        return next(
            (
                session.key
                for session in self._manager.active()
                if any(message_root.id == message_root_id for message_root in session.message_roots)
            ),
            None,
        )

    # --- Detail -------------------------------------------------------------------------

    def _detail(
        self, snapshot: MessageRootSnapshot, message_root: squid_ui.ext.discord.MessageRoot
    ) -> Sequence[ui.LayoutNode]:
        children: list[ui.LayoutNode] = [ui.bullets(*root_summary(snapshot), key="summary")]
        if snapshot.handler_keys:
            children.append(
                ui.section(
                    ui.note(f"generation {snapshot.generation}"),
                    ui.code("\n".join(snapshot.handler_keys)),
                    title=ui.heading("Handlers"),
                )
            )
        children.extend(self._plan_section(snapshot))
        children.append(ui.section(ui.code(dump_lines(preparation(message_root))), title=ui.heading("Preparation")))
        children.append(
            ui.section(
                ui.note("declared fields; collaborators omitted"),
                ui.code(dump(component_state(message_root))),
                title=ui.heading("Component state"),
            )
        )
        children.append(
            ui.section(
                ui.note("cell versions and what each computed last read"),
                ui.code(dump_lines(reactivity(message_root))),
                title=ui.heading("Reactivity"),
            )
        )
        children.append(
            ui.section(
                ui.note("cursors, node values, declared cells"),
                ui.code(dump(presentation_state(message_root.presentation))),
                title=ui.heading("Presentation"),
            )
        )
        return [
            ui.section(*children, title=ui.heading(f"MessageRoot {snapshot.id}")),
            self._controls(back=True),
        ]

    def _plan_section(self, snapshot: MessageRootSnapshot) -> Iterable[ui.LayoutNode]:
        if snapshot.report is None or snapshot.metrics is None:
            yield ui.section(ui.note("nothing has been committed yet"), title=ui.heading("Plan"))
            return
        metrics = snapshot.metrics
        yield ui.section(
            ui.note(
                f"{metrics.work_used} work units · {metrics.target_evaluations} target evaluations · "
                f"cache {'hit' if metrics.cache_hit else 'miss'}"
            ),
            ui.code(plan_text(snapshot)),
            title=ui.heading("Plan"),
        )

    # --- Controls -----------------------------------------------------------------------

    def _controls(self, *, back: bool) -> ui.semantic.Actions:
        controls: list[ui.semantic.Action] = []
        if back:
            controls.append(ui.action("Back", self._back, key="back"))
        controls.extend(
            (
                ui.action("Refresh", self._refresh, key="refresh", emphasis=ui.semantic.Emphasis.SUBTLE),
                ui.action("Close", self._close, key="close", emphasis=ui.semantic.Emphasis.SUBTLE),
            )
        )
        return ui.actions(*controls, key="controls", overflow="menu")

    async def _open(self, event: ui.ChoiceEvent) -> None:
        self.focus = event.selected[0]

    async def _back(self, event: ui.ActionEvent) -> None:
        self.focus = None

    async def _refresh(self, event: ui.ActionEvent) -> None:
        self.revision += 1

    async def _close(self, event: ui.ActionEvent) -> None:
        event.finish_on_success()


class OperationalInspector(ui.Component):
    """The process-wide operational dashboard for the development owner."""

    section: str = ui.state("overview")
    message_root_id: str | None = ui.state(None)
    session_id: str | None = ui.state(None)
    revision: int = ui.state(0)
    notice: ui.TextLike | None = ui.state(None)
    showing_diagnostics: bool = ui.state(False)
    component_selector: str | None = ui.state(None)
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

    @override
    def render(self) -> Sequence[ui.LayoutNode]:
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

    def _overview(self, snapshot: OperationalSnapshot) -> Sequence[ui.LayoutNode]:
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

    def _roots(self, snapshot: OperationalSnapshot) -> Sequence[ui.LayoutNode]:
        if self.message_root_id is not None:
            message_root = squid_ui.ext.discord.live.find(self.message_root_id)
            if message_root is not None:
                if self.component_selector is not None:
                    return self._components(message_root, self.component_selector)
                if self.showing_diagnostics:
                    return self._root_diagnostics(message_root)
                children: list[ui.LayoutNode] = [
                    ui.section(
                        ui.bullets(*root_summary(message_root.snapshot()), key="root_detail"),
                        title=ui.heading(f"MessageRoot {message_root.id}"),
                    ),
                    ui.action_row(
                        self._selector_form("Inspect components"),
                        ui.action("Runtime diagnostics", self._show_diagnostics, key="diagnostics"),
                    ),
                ]
                if self._devtools_runtime.policy.permits(DevToolsAction.REFRESH_MOUNT):
                    children.append(
                        ui.actions(
                            ui.action("Refresh root", self._refresh_selected_root, key="refresh-root"),
                            key="root-actions",
                            overflow="menu",
                        )
                    )
                return (*children, self._controls(back=True))
            notice = ui.md(t"MessageRoot `{self.message_root_id}` is no longer live.")
        else:
            notice = None

        rows = [
            ui.md(
                t"`{message_root.id}` **{message_root.component.rsplit('.', 1)[-1]}** · gen {message_root.generation} · {flags(message_root)}"
            )
            for message_root in snapshot.message_roots
        ]
        nodes: list[ui.LayoutNode] = [
            ui.section(
                ui.bullets(*rows, key="roots", page_size=8) if rows else ui.paragraph("No message roots."),
                title=ui.heading("Message roots"),
            ),
        ]
        if snapshot.message_roots:
            nodes.append(
                ui.choices(
                    *(
                        ui.choice(
                            message_root.component.rsplit(".", 1)[-1], key=message_root.id, description=message_root.id
                        )
                        for message_root in snapshot.message_roots[:25]
                    ),
                    key="message root",
                    on_change=self._open_root,
                )
            )
        if notice is not None:
            nodes.insert(0, ui.status(notice, tone=ui.Tone.WARNING))
        return (*nodes, self._controls(back=True))

    async def _show_diagnostics(self, event: ui.ActionEvent) -> None:
        self.showing_diagnostics = True

    def _root_diagnostics(self, root: squid_ui.ext.discord.MessageRoot) -> Sequence[ui.LayoutNode]:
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
            ("Component state", dump(component_state(root))),
            ("Reactivity", dump_lines(reactivity(root))),
            ("Presentation", dump(presentation_state(root.presentation))),
        )
        body = "\n\n".join(f"{title}\n{content}" for title, content in sections)
        children: list[ui.LayoutNode] = [
            diagnostic_section(f"Runtime diagnostics · {root.id}", body, key="runtime-detail"),
        ]
        asset = scene_attachment(detail.snapshot)
        if asset is not None:
            children.append(
                ui.download(
                    asset,
                    label="Download scene",
                    key="scene",
                    description="Committed scene protocol JSON",
                )
            )
        return (*children, self._controls(back=True))

    def _selector_form(self, label: str) -> ui.semantic.FormTrigger:
        field = ui.forms.TextField(
            key="selector",
            label="Selector (blank for all)",
            required=False,
            placeholder="ActionRow > Button",
            maximum=200,
        )
        form = ui.forms.FormSpec("Inspect components", (field,)).with_prefill(
            {"selector": self.component_selector or ""}
        )
        return ui.form_trigger(label, form, key="inspect-components", on_submit=self._inspect_components)

    async def _inspect_components(self, event: ui.SubmitEvent) -> None:
        self.component_selector = str(event.values.get("selector") or "").strip()

    def _components(self, root: squid_ui.ext.discord.MessageRoot, selector: str) -> Sequence[ui.LayoutNode]:
        rows: list[str] = []
        views = root.delivered_views
        try:
            for index, view in enumerate(views, 1):
                for match in query(view, selector or "*").all():
                    node = match.node
                    label = getattr(node, "label", None) or getattr(node, "content", None) or ""
                    rows.append(f"{index} · {match.path} · {type(node).__name__} {str(label)[:72]}".rstrip())
        except SelectorSyntaxError as error:
            body = ui.paragraph(str(error))
        else:
            body = (
                ui.bullets(*rows, key="matches", page_size=6)
                if rows
                else ui.paragraph("No matching components." if views else "No delivered view.")
            )
        return (
            ui.section(body, title=ui.heading(f"Components · {selector or 'all'}")),
            self._selector_form("Change selector"),
            self._controls(back=True),
        )

    def _sessions(self, snapshot: OperationalSnapshot) -> Sequence[ui.LayoutNode]:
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
        nodes: list[ui.LayoutNode] = [
            ui.section(
                ui.bullets(*rows, key="sessions", page_size=8) if rows else ui.paragraph("No live sessions."),
                title=ui.heading("Live sessions"),
            ),
        ]
        if snapshot.sessions:
            nodes.append(
                ui.choices(
                    *(
                        ui.choice(
                            session.key[:100],
                            key=session.id,
                            description=session.id,
                        )
                        for session in snapshot.sessions[:25]
                    ),
                    key="session",
                    on_change=self._open_session,
                )
            )
        if notice is not None:
            nodes.insert(0, ui.status(notice, tone=ui.Tone.WARNING))
        return (*nodes, self._controls(back=True))

    def _queues(self, snapshot: OperationalSnapshot) -> Sequence[ui.LayoutNode]:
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

    def _profile(self, snapshot: OperationalSnapshot) -> Sequence[ui.LayoutNode]:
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

    def _persistence(self, snapshot: OperationalSnapshot) -> Sequence[ui.LayoutNode]:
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
                record_lines = (
                    "No persisted records."
                    if not records
                    else "\n".join(
                        f"{record.key} scope={record.scope} snapshot={record.snapshot_bytes}B record={record.record_bytes}B"
                        for record in records
                    )
                )
                record_nodes.append(diagnostic_section("Persisted records", record_lines, key="records"))
                if records and self._devtools_runtime.policy.permits(DevToolsAction.PURGE_PERSISTENCE):
                    record_nodes.append(
                        ui.choices(
                            *(
                                ui.choice(record.key, key=record.key, description=record.scope)
                                for record in records[:25]
                            ),
                            key="purge-records",
                            selection=self.selected_records,
                            on_change=self._select_records,
                            minimum=0,
                            maximum=min(25, len(records)),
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

    def _routes(self) -> Sequence[ui.LayoutNode]:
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

    def _activity(self, snapshot: OperationalSnapshot) -> Sequence[ui.LayoutNode]:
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
        controls.extend(
            (
                ui.action("Refresh", self._refresh, key="refresh", emphasis=ui.semantic.Emphasis.SUBTLE),
                ui.action("Close", self._close, key="close", emphasis=ui.semantic.Emphasis.SUBTLE),
            )
        )
        return ui.actions(*controls, key="controls", overflow="menu")

    async def _select_section(self, event: ui.ChoiceEvent) -> None:
        self.component_selector = None
        self.section = event.selected[0]
        self.showing_diagnostics = False
        self.notice = None
        self.message_root_id = None
        self.session_id = None
        self.confirming_session = None
        self.selected_records = ()
        self.confirming_action = None

    async def _open_root(self, event: ui.ChoiceEvent) -> None:
        self.component_selector = None
        self.showing_diagnostics = False
        self.notice = None
        self.message_root_id = event.selected[0]

    async def _open_session(self, event: ui.ChoiceEvent) -> None:
        self.notice = None
        self.session_id = event.selected[0]

    async def _select_records(self, event: ui.ChoiceEvent) -> None:
        self.selected_records = event.selected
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
        if self.component_selector is not None or self.showing_diagnostics:
            self.component_selector = None
            self.showing_diagnostics = False
        elif self.message_root_id is not None or self.session_id is not None:
            self.message_root_id = None
            self.session_id = None
            self.confirming_session = None
        else:
            self.confirming_action = None
            self.selected_records = ()
            self.section = DevToolsSection.OVERVIEW

    async def _refresh(self, event: ui.ActionEvent) -> None:
        del event
        if self.section == DevToolsSection.PERSISTENCE and self._devtools_runtime.durable is not None:
            await self.persistence_records.reload()
        self.revision += 1

    async def _close(self, event: ui.ActionEvent) -> None:
        event.finish_on_success()
