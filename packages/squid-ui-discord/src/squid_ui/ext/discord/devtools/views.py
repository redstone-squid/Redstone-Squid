"""Discord dashboards for live message roots and operational diagnostics.

The host authorizes access before opening a dashboard. Labels remain untranslated
because the panels primarily display Python identifiers and diagnostic event codes.
"""

from collections.abc import Awaitable, Callable, Hashable, Iterable, Sequence
from enum import StrEnum
from typing import override

import discord
import squid_ui as sl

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


class MessageRootInspector(sl.Component):
    """Inspect current roots and one selected root, rereading process state each render.

    The Refresh action invalidates the panel so finished roots disappear on its next render.
    """

    focus: str | None = sl.state(None)
    revision: int = sl.state(0)
    """Bumped by Refresh. A handler that changes nothing leaves the message root clean and the
    message stale, so re-reading the world has to be a state change like any other."""

    own_id: str | None = sl.state(None)
    """This panel's own message root id, set by the cog once the message root exists — it is in the list
    like everything else, and unlabelled it reads as a mystery session."""

    def __init__(self, *, focus: str | None = None, manager: squid_ui.ext.discord.SessionManager | None = None) -> None:
        self.focus = focus
        self._manager = manager

    @override
    def render(self) -> Sequence[sl.LayoutNode]:
        # Both are explicit invalidation tokens for process state that is not itself
        # reactive. Observe them even when an empty manager makes their usual branches
        # unreachable, otherwise a cached empty list cannot be refreshed.
        _ = self.revision, self.own_id
        message_roots = squid_ui.ext.discord.message_roots()
        if self.focus is not None:
            target = squid_ui.ext.discord.live.find(self.focus)
            if target is not None:
                return self._detail(target.snapshot(), target)
        return self._list(message_roots)

    # --- List ---------------------------------------------------------------------------

    def _list(self, message_roots: Sequence[squid_ui.ext.discord.MessageRoot]) -> Sequence[sl.LayoutNode]:
        # Newest first: the session someone is asking about is almost always the one they
        # just opened.
        snapshots = sorted(
            (message_root.snapshot() for message_root in message_roots), key=lambda snapshot: snapshot.age
        )
        missing = self.focus is not None
        body: sl.LayoutNode
        if snapshots:
            body = sl.bullets(*(self._row(snapshot) for snapshot in snapshots), key="roots", page_size=8)
        else:
            body = sl.paragraph("Nothing is mounted. Open a panel and run this again.")

        nodes: list[sl.LayoutNode] = [sl.section(body, title=sl.heading(f"Message roots — {len(snapshots)}"))]
        if missing:
            nodes.insert(0, sl.status(sl.md(t"MessageRoot `{self.focus}` is no longer live."), tone=sl.Tone.WARNING))
        if snapshots:
            nodes.append(
                sl.choices(
                    *(
                        sl.choice(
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

    def _row(self, snapshot: squid_ui.ext.discord.MessageRootSnapshot) -> sl.TextLike:
        mine = sl.md(" *(this panel)*") if snapshot.id == self.own_id else ""
        key = self._session_key(snapshot.id)
        session = "" if key is None else sl.md(t" · session `{key!r}`")
        location = (
            "" if snapshot.address is None else sl.text.Text(t" · {sl.text_link('jump', snapshot.address.jump_url)}")
        )
        return sl.md(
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
        self, snapshot: squid_ui.ext.discord.MessageRootSnapshot, message_root: squid_ui.ext.discord.MessageRoot
    ) -> Sequence[sl.LayoutNode]:
        children: list[sl.LayoutNode] = [sl.bullets(*root_summary(snapshot), key="summary")]
        if snapshot.handler_keys:
            children.append(
                sl.section(
                    sl.note(f"generation {snapshot.generation}"),
                    sl.code("\n".join(snapshot.handler_keys)),
                    title=sl.heading("Handlers"),
                )
            )
        children.extend(self._plan_section(snapshot))
        children.append(sl.section(sl.code(dump_lines(preparation(message_root))), title=sl.heading("Preparation")))
        children.append(
            sl.section(
                sl.note("declared fields; collaborators omitted"),
                sl.code(dump(component_state(message_root))),
                title=sl.heading("Component state"),
            )
        )
        children.append(
            sl.section(
                sl.note("cell versions and what each computed last read"),
                sl.code(dump_lines(reactivity(message_root))),
                title=sl.heading("Reactivity"),
            )
        )
        children.append(
            sl.section(
                sl.note("cursors, node values, declared cells"),
                sl.code(dump(presentation_state(message_root.presentation))),
                title=sl.heading("Presentation"),
            )
        )
        return [
            sl.section(*children, title=sl.heading(f"MessageRoot {snapshot.id}")),
            self._controls(back=True),
        ]

    def _plan_section(self, snapshot: squid_ui.ext.discord.MessageRootSnapshot) -> Iterable[sl.LayoutNode]:
        if snapshot.report is None or snapshot.metrics is None:
            yield sl.section(sl.note("nothing has been committed yet"), title=sl.heading("Plan"))
            return
        metrics = snapshot.metrics
        yield sl.section(
            sl.note(
                f"{metrics.work_used} work units · {metrics.target_evaluations} target evaluations · "
                f"cache {'hit' if metrics.cache_hit else 'miss'}"
            ),
            sl.code(plan_text(snapshot)),
            title=sl.heading("Plan"),
        )

    # --- Controls -----------------------------------------------------------------------

    def _controls(self, *, back: bool) -> sl.semantic.Actions:
        controls: list[sl.semantic.Action] = []
        if back:
            controls.append(sl.action("Back", self._back, key="back"))
        controls.extend(
            (
                sl.action("Refresh", self._refresh, key="refresh", emphasis=sl.semantic.Emphasis.SUBTLE),
                sl.action("Close", self._close, key="close", emphasis=sl.semantic.Emphasis.SUBTLE),
            )
        )
        return sl.actions(*controls, key="controls", overflow="menu")

    async def _open(self, event: sl.ChoiceEvent) -> None:
        self.focus = event.selected[0]

    async def _back(self, event: sl.ActionEvent) -> None:
        self.focus = None

    async def _refresh(self, event: sl.ActionEvent) -> None:
        self.revision += 1

    async def _close(self, event: sl.ActionEvent) -> None:
        event.finish_on_success()


class OperationalInspector(sl.Component):
    """The process-wide operational dashboard for the development owner."""

    section: str = sl.state("overview")
    message_root_id: str | None = sl.state(None)
    session_id: str | None = sl.state(None)
    revision: int = sl.state(0)
    notice: sl.TextLike | None = sl.state(None)
    showing_diagnostics: bool = sl.state(False)
    component_selector: str | None = sl.state(None)
    confirming_session: str | None = sl.state(None)
    confirming_action: str | None = sl.state(None)
    selected_records: tuple[str, ...] = sl.state(())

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

    @sl.resource(pending=sl.resources.PendingMode.EXPLICIT)
    async def persistence_records(self) -> tuple[DurableRecordInspection, ...]:
        """Load persisted record metadata while the persistence section exists."""
        return await self._devtools_runtime.records()

    @override
    def render(self) -> Sequence[sl.LayoutNode]:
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
        return (sl.status(self.notice, tone=sl.Tone.INFO), *content)

    def _overview(self, snapshot: OperationalSnapshot) -> Sequence[sl.LayoutNode]:
        counts = [
            f"roots        {len(snapshot.message_roots)}",
            f"sessions     {len(snapshot.sessions)}",
            f"scheduler     {scheduler_summary(snapshot.scheduler)}",
            f"topics      {topic_summary(snapshot.topics)}",
            f"profile     {profile_summary(snapshot.profiler)}",
            f"persistence {durable_summary(snapshot.durable)}",
        ]
        return [
            sl.section(
                sl.code("\n".join(counts)),
                sl.download(
                    operational_attachment(snapshot),
                    label="Download snapshot",
                    key="operational-snapshot",
                    description="Bounded JSON diagnostics from this refresh",
                ),
                title=sl.heading("Operational dashboard"),
            ),
            self._controls(),
        ]

    def _roots(self, snapshot: OperationalSnapshot) -> Sequence[sl.LayoutNode]:
        if self.message_root_id is not None:
            message_root = squid_ui.ext.discord.live.find(self.message_root_id)
            if message_root is not None:
                if self.component_selector is not None:
                    return self._components(message_root, self.component_selector)
                if self.showing_diagnostics:
                    return self._root_diagnostics(message_root)
                children: list[sl.LayoutNode] = [
                    sl.section(
                        sl.bullets(*root_summary(message_root.snapshot()), key="root_detail"),
                        title=sl.heading(f"MessageRoot {message_root.id}"),
                    ),
                    sl.action_row(
                        self._selector_form("Inspect components"),
                        sl.action("Runtime diagnostics", self._show_diagnostics, key="diagnostics"),
                    ),
                ]
                if self._devtools_runtime.policy.permits(DevToolsAction.REFRESH_MOUNT):
                    children.append(
                        sl.actions(
                            sl.action("Refresh root", self._refresh_selected_root, key="refresh-root"),
                            key="root-actions",
                            overflow="menu",
                        )
                    )
                return (*children, self._controls(back=True))
            notice = sl.md(t"MessageRoot `{self.message_root_id}` is no longer live.")
        else:
            notice = None

        rows = [
            sl.md(
                t"`{message_root.id}` **{message_root.component.rsplit('.', 1)[-1]}** · gen {message_root.generation} · {flags(message_root)}"
            )
            for message_root in snapshot.message_roots
        ]
        nodes: list[sl.LayoutNode] = [
            sl.section(
                sl.bullets(*rows, key="roots", page_size=8) if rows else sl.paragraph("No message roots."),
                title=sl.heading("Message roots"),
            ),
        ]
        if snapshot.message_roots:
            nodes.append(
                sl.choices(
                    *(
                        sl.choice(
                            message_root.component.rsplit(".", 1)[-1], key=message_root.id, description=message_root.id
                        )
                        for message_root in snapshot.message_roots[:25]
                    ),
                    key="message root",
                    on_change=self._open_root,
                )
            )
        if notice is not None:
            nodes.insert(0, sl.status(notice, tone=sl.Tone.WARNING))
        return (*nodes, self._controls(back=True))

    async def _show_diagnostics(self, event: sl.ActionEvent) -> None:
        self.showing_diagnostics = True

    def _root_diagnostics(self, root: squid_ui.ext.discord.MessageRoot) -> Sequence[sl.LayoutNode]:
        detail = self._devtools_runtime.inspect_root(root.id)
        histories = (
            "\n".join(
                f"{history.name}: undo={len(history.undo)} redo={len(history.redo)} limit={history.limit}"
                for history in detail.histories
            )
            or "(none)"
        )
        children: list[sl.LayoutNode] = [
            sl.section(
                sl.bullets(
                    sl.md(t"**Middleware**\n{dump(detail.middleware)}"),
                    sl.md(t"**Observed**\n{dump(detail.observed)}"),
                    sl.md(t"**Followed**\n{dump(detail.followed)}"),
                    sl.md(t"**History**\n{histories}"),
                    key="runtime-detail",
                ),
                title=sl.heading(f"Runtime diagnostics · {root.id}"),
            ),
            sl.section(sl.code(plan_text(detail.snapshot)), title=sl.heading("Plan")),
            sl.section(
                sl.code(dump(component_state(root))),
                title=sl.heading("Component state"),
            ),
            sl.section(sl.code(dump_lines(reactivity(root))), title=sl.heading("Reactivity")),
            sl.section(
                sl.code(dump(presentation_state(root.presentation))),
                title=sl.heading("Presentation"),
            ),
        ]
        asset = scene_attachment(detail.snapshot)
        if asset is not None:
            children.append(
                sl.download(
                    asset,
                    label="Download scene",
                    key="scene",
                    description="Committed scene protocol JSON",
                )
            )
        return (*children, self._controls(back=True))

    def _selector_form(self, label: str) -> sl.semantic.FormTrigger:
        field = sl.forms.TextField(
            key="selector",
            label="Selector (blank for all)",
            required=False,
            placeholder="ActionRow > Button",
            maximum=200,
        )
        form = sl.forms.FormSpec("Inspect components", (field,)).with_prefill(
            {"selector": self.component_selector or ""}
        )
        return sl.form_trigger(label, form, key="inspect-components", on_submit=self._inspect_components)

    async def _inspect_components(self, event: sl.SubmitEvent) -> None:
        self.component_selector = str(event.values.get("selector") or "").strip()

    def _components(self, root: squid_ui.ext.discord.MessageRoot, selector: str) -> Sequence[sl.LayoutNode]:
        rows: list[str] = []
        views = root.delivered_views
        try:
            for index, view in enumerate(views, 1):
                for match in query(view, selector or "*").all():
                    node = match.node
                    label = getattr(node, "label", None) or getattr(node, "content", None) or ""
                    rows.append(f"{index} · {match.path} · {type(node).__name__} {str(label)[:72]}".rstrip())
        except SelectorSyntaxError as error:
            body = sl.paragraph(str(error))
        else:
            body = (
                sl.bullets(*rows, key="matches", page_size=6)
                if rows
                else sl.paragraph("No matching components." if views else "No delivered view.")
            )
        return (
            sl.section(body, title=sl.heading(f"Components · {selector or 'all'}")),
            self._selector_form("Change selector"),
            self._controls(back=True),
        )

    def _sessions(self, snapshot: OperationalSnapshot) -> Sequence[sl.LayoutNode]:
        if self.session_id is not None:
            session = next((item for item in snapshot.sessions if item.id == self.session_id), None)
            if session is not None:
                detail_nodes: list[sl.LayoutNode] = [
                    sl.section(
                        sl.bullets(
                            sl.md(t"**Id**\n`{session.id}`"),
                            sl.md(t"**Key**\n`{session.key}`"),
                            sl.md(t"**Actor**\n{session.actor_id if session.actor_id is not None else 'none'}"),
                            sl.md(t"**Members**\n{members(session)}"),
                            sl.md(t"**Mounts**\n{dump(session.message_roots)}"),
                            key="session_detail",
                        ),
                        title=sl.heading(f"Session {session.id}"),
                    ),
                ]
                if self._devtools_runtime.policy.permits(DevToolsAction.CLOSE_SESSION):
                    confirmation = (
                        sl.actions(
                            sl.action("Confirm close", self._confirm_close_session, key="confirm-close"),
                            sl.action("Cancel", self._cancel_close_session, key="cancel-close"),
                            key="confirmation",
                            overflow="menu",
                        )
                        if self.confirming_session == session.id
                        else sl.actions(
                            sl.action("Close session", self._request_close_session, key="close-session"),
                            key="session-actions",
                            overflow="menu",
                        )
                    )
                    detail_nodes.append(confirmation)
                return (*detail_nodes, self._controls(back=True))
            notice = sl.md(t"Session `{self.session_id}` is no longer live.")
        else:
            notice = None

        rows = [
            sl.md(
                t"`{session.id}` · key `{session.key}` · roots={len(session.message_roots)} · members={members(session)}"
            )
            for session in snapshot.sessions
        ]
        nodes: list[sl.LayoutNode] = [
            sl.section(
                sl.bullets(*rows, key="sessions", page_size=8) if rows else sl.paragraph("No live sessions."),
                title=sl.heading("Live sessions"),
            ),
        ]
        if snapshot.sessions:
            nodes.append(
                sl.choices(
                    *(
                        sl.choice(
                            (str(session.key)[:100] if session.key is not None else session.id),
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
            nodes.insert(0, sl.status(notice, tone=sl.Tone.WARNING))
        return (*nodes, self._controls(back=True))

    def _queues(self, snapshot: OperationalSnapshot) -> Sequence[sl.LayoutNode]:
        lines = [
            f"scheduler  {scheduler_summary(snapshot.scheduler)}",
            f"topics   {topic_summary(snapshot.topics)}",
        ]
        if snapshot.topics is not None:
            lines.extend(
                f"  {topic.topic} subscribers={topic.subscribers} queued={topic.queued} in_flight={topic.in_flight}"
                for topic in snapshot.topics.topics
            )
        nodes: list[sl.LayoutNode] = [sl.section(sl.code("\n".join(lines)), title=sl.heading("Queues and subscribers"))]
        if self._devtools_runtime.policy.permits(DevToolsAction.WAIT_IDLE):
            nodes.append(
                sl.actions(
                    sl.action("Wait for idle", self._wait_idle, key="wait-idle"), key="queue-actions", overflow="menu"
                )
            )
        return (*nodes, self._controls(back=True))

    def _profile(self, snapshot: OperationalSnapshot) -> Sequence[sl.LayoutNode]:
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
        nodes: list[sl.LayoutNode] = [
            sl.section(sl.code("\n".join(lines)), title=sl.heading("Profiler")),
            sl.section(
                sl.code("\n".join(trace_summary(trace) for trace in traces) or "No retained traces."),
                title=sl.heading("Recent traces"),
            ),
        ]
        if self._devtools_runtime.policy.permits(DevToolsAction.CLEAR_PROFILE):
            nodes.append(
                sl.actions(
                    sl.action("Clear profile", self._clear_profile, key="clear-profile"),
                    key="profile-actions",
                    overflow="menu",
                )
            )
        return (*nodes, self._controls(back=True))

    def _persistence(self, snapshot: OperationalSnapshot) -> Sequence[sl.LayoutNode]:
        durable = snapshot.durable
        record_nodes: list[sl.LayoutNode] = []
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
                record_state.previous if isinstance(record_state, sl.resources.Pending | sl.resources.Failed) else None
            )
            if isinstance(record_state, sl.resources.Ready):
                records = record_state.value
            elif previous is not None:
                records = previous.value
            else:
                records = ()
            if isinstance(record_state, sl.resources.Pending) and previous is None:
                record_nodes.append(sl.status("Loading persisted records."))
            elif isinstance(record_state, sl.resources.Failed) and previous is None:
                record_nodes.append(sl.status(f"Record load failed: {record_state.error}", tone=sl.Tone.WARNING))
            else:
                record_lines = (
                    "No persisted records."
                    if not records
                    else "\n".join(
                        f"{record.key} scope={record.scope} snapshot={record.snapshot_bytes}B record={record.record_bytes}B"
                        for record in records
                    )
                )
                record_nodes.append(sl.section(sl.code(record_lines), title=sl.heading("Persisted records")))
                if records and self._devtools_runtime.policy.permits(DevToolsAction.PURGE_PERSISTENCE):
                    record_nodes.append(
                        sl.choices(
                            *(
                                sl.choice(record.key, key=record.key, description=record.scope)
                                for record in records[:25]
                            ),
                            key="purge-records",
                            selection=self.selected_records,
                            on_change=self._select_records,
                            minimum=0,
                            maximum=min(25, len(records)),
                        )
                    )
        nodes: list[sl.LayoutNode] = [sl.section(sl.code(body), title=sl.heading("Persistence")), *record_nodes]
        actions: list[sl.semantic.Action] = []
        if durable is not None and self._devtools_runtime.policy.permits(DevToolsAction.FLUSH_PERSISTENCE):
            actions.append(sl.action("Flush", self._flush_persistence, key="flush"))
        if durable is not None and self._devtools_runtime.policy.permits(DevToolsAction.RECOVER_PERSISTENCE):
            if self.confirming_action == DevToolsAction.RECOVER_PERSISTENCE:
                actions.extend(
                    (
                        sl.action("Confirm recovery", self._confirm_recovery, key="confirm-recovery"),
                        sl.action("Cancel", self._cancel_action, key="cancel-recovery"),
                    )
                )
            else:
                actions.append(sl.action("Recover", self._request_recovery, key="recover"))
        if (
            durable is not None
            and self.selected_records
            and self._devtools_runtime.policy.permits(DevToolsAction.PURGE_PERSISTENCE)
        ):
            if self.confirming_action == DevToolsAction.PURGE_PERSISTENCE:
                actions.extend(
                    (
                        sl.action("Confirm purge", self._confirm_purge, key="confirm-purge"),
                        sl.action("Cancel", self._cancel_action, key="cancel-purge"),
                    )
                )
            else:
                actions.append(sl.action("Purge selected", self._request_purge, key="purge"))
        if actions:
            nodes.append(sl.actions(*actions, key="persistence-actions", overflow="menu"))
        return (*nodes, self._controls(back=True))

    def _routes(self) -> Sequence[sl.LayoutNode]:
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
        return (sl.section(sl.code(body), title=sl.heading("Routed controls")), self._controls(back=True))

    def _activity(self, snapshot: OperationalSnapshot) -> Sequence[sl.LayoutNode]:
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
            sl.section(sl.code(event_text), title=sl.heading("Action results")),
            sl.section(sl.code(timeline), title=sl.heading("Dispatch timeline")),
            self._controls(back=True),
        )

    def _section_choices(self) -> sl.LayoutNode:
        return sl.choices(
            sl.choice("Overview", key="overview"),
            sl.choice("Roots", key="roots"),
            sl.choice("Sessions", key="sessions"),
            sl.choice("Routes", key="routes"),
            sl.choice("Activity", key="activity"),
            sl.choice("Queues", key="queues"),
            sl.choice("Profiler", key="profile"),
            sl.choice("Persistence", key="persistence"),
            key="section",
            selection=(self.section,),
            on_change=self._select_section,
        )

    def _controls(self, *, back: bool = False) -> sl.semantic.Actions:
        controls: list[sl.semantic.Action] = []
        if back:
            controls.append(sl.action("Back", self._back, key="back"))
        controls.extend(
            (
                sl.action("Refresh", self._refresh, key="refresh", emphasis=sl.semantic.Emphasis.SUBTLE),
                sl.action("Close", self._close, key="close", emphasis=sl.semantic.Emphasis.SUBTLE),
            )
        )
        return sl.actions(*controls, key="controls", overflow="menu")

    async def _select_section(self, event: sl.ChoiceEvent) -> None:
        self.component_selector = None
        self.section = event.selected[0]
        self.showing_diagnostics = False
        self.notice = None
        self.message_root_id = None
        self.session_id = None
        self.confirming_session = None
        self.selected_records = ()
        self.confirming_action = None

    async def _open_root(self, event: sl.ChoiceEvent) -> None:
        self.component_selector = None
        self.showing_diagnostics = False
        self.notice = None
        self.message_root_id = event.selected[0]

    async def _open_session(self, event: sl.ChoiceEvent) -> None:
        self.notice = None
        self.session_id = event.selected[0]

    async def _select_records(self, event: sl.ChoiceEvent) -> None:
        self.selected_records = event.selected
        self.confirming_action = None

    async def _request_close_session(self, event: sl.ActionEvent) -> None:
        self.confirming_session = self.session_id

    async def _cancel_close_session(self, event: sl.ActionEvent) -> None:
        self.confirming_session = None

    async def _confirm_close_session(self, event: sl.ActionEvent) -> None:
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
                    self.notice = sl.md(t"Session `{session_id}` closed.")
                    self.session_id = None

        self.confirming_session = None
        event.on_success(close, name="Close session from devtools")

    def _run_operation(
        self,
        event: sl.ActionEvent,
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

    async def _refresh_selected_root(self, event: sl.ActionEvent) -> None:
        message_root_id = self.message_root_id
        if message_root_id is None:
            return

        async def refresh() -> str:
            return (await self._devtools_runtime.refresh_root(message_root_id)).detail

        self._run_operation(event, refresh, name="Refresh")

    async def _wait_idle(self, event: sl.ActionEvent) -> None:
        async def wait() -> str:
            return (await self._devtools_runtime.wait_idle()).detail

        self._run_operation(event, wait, name="Wait")

    async def _clear_profile(self, event: sl.ActionEvent) -> None:
        async def clear() -> str:
            return self._devtools_runtime.clear_profile().detail

        self._run_operation(event, clear, name="Clear")

    async def _flush_persistence(self, event: sl.ActionEvent) -> None:
        async def flush() -> str:
            return (await self._devtools_runtime.flush_persistence()).detail

        self._run_operation(event, flush, name="Flush")

    async def _request_recovery(self, event: sl.ActionEvent) -> None:
        del event
        self.confirming_action = DevToolsAction.RECOVER_PERSISTENCE

    async def _cancel_action(self, event: sl.ActionEvent) -> None:
        del event
        self.confirming_action = None

    async def _confirm_recovery(self, event: sl.ActionEvent) -> None:
        async def recover() -> str:
            return (await self._devtools_runtime.recover_persistence(confirmed=True)).detail

        self.confirming_action = None
        self._run_operation(event, recover, name="Recovery")

    async def _request_purge(self, event: sl.ActionEvent) -> None:
        self.confirming_action = DevToolsAction.PURGE_PERSISTENCE

    async def _confirm_purge(self, event: sl.ActionEvent) -> None:
        record_keys = self.selected_records

        async def purge() -> str:
            results = await self._devtools_runtime.purge_persistence(record_keys, confirmed=True)
            with transaction():
                self.selected_records = ()
            await self.persistence_records.reload()
            return f"Persistence purge completed; deleted={sum(result.deleted for result in results)}."

        self.confirming_action = None
        self._run_operation(event, purge, name="Purge")

    async def _back(self, event: sl.ActionEvent) -> None:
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

    async def _refresh(self, event: sl.ActionEvent) -> None:
        del event
        if self.section == DevToolsSection.PERSISTENCE and self._devtools_runtime.durable is not None:
            await self.persistence_records.reload()
        self.revision += 1

    async def _close(self, event: sl.ActionEvent) -> None:
        event.finish_on_success()
