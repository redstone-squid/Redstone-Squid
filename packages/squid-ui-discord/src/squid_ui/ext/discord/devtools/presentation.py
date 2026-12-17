"""Format diagnostic snapshots and downloadable reports for developer dashboards."""

import dataclasses
import json
import pprint
from collections.abc import Mapping
from datetime import datetime
from enum import Enum
from typing import TYPE_CHECKING

import squid_ui as ui
from squid_reactivity.diagnostics import (
    CausalEventSnapshot,
    ContinuationFailureSnapshot,
    OperationEventSnapshot,
    ResourceEventSnapshot,
    TransactionResultSnapshot,
    inspect_model,
)
from squid_reactivity.topics import CellAddress, DependencyAddress, TopicBusStats
from squid_reactivity.transactions import CausalRef
from squid_ui.ext.discord.access import AccessPolicy, Check, Everyone, Owner, Users
from squid_ui.ext.discord.devtools.runtime import OperationalSnapshot, SessionInspection
from squid_ui.ext.discord.messages.contracts import MessageRootSnapshot, MessageRootStatus
from squid_ui.ext.discord.messages.root import MessageRoot
from squid_ui.ext.discord.messages.scheduler import MessageRootSchedulerSnapshot
from squid_ui.planning.request import CompositionOptions
from squid_ui.planning.result import PlanReuse, PlanSeverity
from squid_ui.profiling import RuntimeSnapshot, RuntimeTrace

if TYPE_CHECKING:
    # Annotations only; keep the optional `durable` extra out of runtime imports.
    from squid_ui.ext.discord.durability import DurableRuntimeSnapshot, RecoveryReport


def plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def scheduler_summary(snapshot: MessageRootSchedulerSnapshot | None) -> str:
    if snapshot is None:
        return "Message updates: sent as they happen, with no update queue."
    if not (snapshot.queued or snapshot.in_flight or snapshot.redeliver):
        return f"Message updates: idle, {snapshot.delivered:,} sent so far."
    resend = f", {snapshot.redeliver} to resend" if snapshot.redeliver else ""
    return f"Message updates: {snapshot.queued} waiting, {snapshot.in_flight} sending{resend}."


def topic_summary(snapshot: TopicBusStats | None) -> str:
    if snapshot is None:
        return "Live updates: no topic bus."
    busy = "idle" if not (snapshot.queued or snapshot.in_flight) else f"{snapshot.queued} waiting"
    return f"Live updates: {plural(len(snapshot.topics), 'topic')} with listeners, {busy}."


def recovery_summary(report: RecoveryReport | None) -> str:
    if report is None:
        return "no recovery has run"
    return f"last recovery restored {len(report.restored)} and failed {len(report.failed)}"


def profile_summary(snapshot: RuntimeSnapshot) -> str:
    health = snapshot.health
    return (
        f"Operations: {health.active} running now; recently {health.retained_slow} slow "
        f"and {health.retained_failed} failed."
    )


def durable_summary(snapshot: DurableRuntimeSnapshot | None) -> str:
    if snapshot is None:
        return "Saved sessions: off."
    state = "" if snapshot.running else ", but saving has stopped"
    return f"Saved sessions: {len(snapshot.active)} open, {len(snapshot.dirty)} with unsaved changes{state}."


def health(snapshot: OperationalSnapshot) -> tuple[ui.Tone, str]:
    """One sentence on whether anything in the process needs attention."""
    problems: list[str] = []
    if snapshot.scheduler is not None and snapshot.scheduler.failed:
        problems.append(f"{plural(snapshot.scheduler.failed, 'message update')} failed")
    if snapshot.topics is not None and snapshot.topics.failed:
        problems.append(f"{plural(snapshot.topics.failed, 'live update')} failed")
    if failed := snapshot.profiler.health.retained_failed:
        problems.append(f"{plural(failed, 'operation')} failed recently")
    if missed := snapshot.profiler.health.retained_deadline_misses:
        problems.append(f"{plural(missed, 'operation')} missed a deadline")
    if snapshot.durable is not None and not snapshot.durable.running:
        problems.append("saved sessions are not being saved")
    if not problems:
        return ui.Tone.SUCCESS, "Nothing has failed recently."
    return ui.Tone.WARNING, f"Needs a look: {'; '.join(problems)}."


def diagnostic_section(title: str, body: str, *, key: str) -> ui.semantic.Section:
    """Page one log per tab and offer very large dumps as a file.

    The planner validates every page combination before publishing. Keep the
    inline report to a few messages even when inspecting unbounded state.
    """
    if len(body) <= 12_000:
        return ui.section(ui.code(body).paged(key=key), title=ui.heading(title))
    asset = ui.assets.Asset(
        key=key,
        name=f"{key}.txt",
        media_type="text/plain",
        source=ui.assets.InlineAsset(body.encode()),
    )
    return ui.section(
        ui.code(body[:1500] + "\n…"),
        ui.download(asset, label="Download full report", key=key),
        title=ui.heading(title),
    )


def scene_attachment(snapshot: MessageRootSnapshot) -> ui.assets.Asset | None:
    """The message root's committed scene as the protocol JSON, for reading outside Discord."""
    if snapshot.scene is None:
        return None
    return ui.assets.Asset(
        key="scene",
        name=f"scene-{snapshot.id}-gen{snapshot.generation}.json",
        media_type="application/json",
        source=ui.assets.InlineAsset(ui.scene.Codec.dumps(snapshot.scene).encode()),
    )


def operational_attachment(
    snapshot: OperationalSnapshot,
) -> ui.assets.Asset:
    """The operational snapshot as an inline JSON download."""
    encoded = json.dumps(snapshot, default=_json_default, indent=2, sort_keys=True).encode()
    return ui.assets.Asset(
        key="operational-snapshot",
        name="squid-operational-snapshot.json",
        media_type="application/json",
        source=ui.assets.InlineAsset(encoded),
    )


def _json_default(value: object) -> object:
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {field.name: getattr(value, field.name) for field in dataclasses.fields(value)}
    if isinstance(value, Mapping):
        return dict(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    return repr(value)


def trace_summary(trace: RuntimeTrace) -> str:
    late = ", missed its deadline" if trace.deadline_missed else ""
    return (
        f"{trace.name} ({trace.operation.value.replace('_', ' ')}) {trace.result.status.value} "
        f"in {trace.duration * 1000:.1f}ms{late}"
    )


def _cause(cause: CausalRef | None) -> str:
    return "" if cause is None else f", caused by {cause.kind} {cause.identity}"


def event_summary(event: CausalEventSnapshot) -> str:
    match event:
        case TransactionResultSnapshot():
            reason = "" if event.reason is None else f" ({event.reason})"
            conflict = "" if event.conflict is None else f", conflicting with {event.conflict.target_id}"
            return (
                f"{event.name} {event.terminal}{reason}: changed {plural(event.changes.cells, 'value')}"
                f"{conflict}{_cause(event.cause)}"
            )
        case OperationEventSnapshot():
            return f"Operation {event.name} {event.status}{_cause(event.cause)}"
        case ResourceEventSnapshot():
            return f"Resource {event.name} {event.status}{_cause(event.cause)}"
        case ContinuationFailureSnapshot():
            return f"Follow-up {event.callback} failed while {event.stage}{_cause(event.cause)}"


def plan_text(snapshot: MessageRootSnapshot) -> str:
    """Render the retained plan report, grouping adaptations by severity."""
    report = snapshot.report
    if report is None:
        return "Nothing has been committed yet, so this message root has no plan report."
    lines = [
        f"scene    {report.scene_fingerprint or '—'}",
    ]
    if not report.events:
        return "\n".join((*lines, "", "no adaptations — the layout fit as authored"))
    severities = dict.fromkeys(event.severity for event in report.events)
    for severity in severities:
        lines.extend(("", severity.value.upper()))
        lines.extend(
            f"{event.code} at {event.path}\n    {event.message}"
            for event in report.events
            if event.severity is severity
        )
    return "\n".join(lines)


@dataclasses.dataclass(frozen=True, slots=True)
class Condition:
    """How a message root is doing, as a word for lists and a sentence for its page."""

    tone: ui.Tone
    word: str
    sentence: str

    @classmethod
    def of(cls, snapshot: MessageRootSnapshot) -> Condition:
        if snapshot.finished:
            return cls(ui.Tone.NEUTRAL, "closed", "Closed. It no longer answers presses.")
        if snapshot.lifecycle is MessageRootStatus.RENEWAL_ARMED:
            return cls(
                ui.Tone.INFO,
                "renewing",
                "Showing the renewal prompt, because Discord's edit access to this private message is ending.",
            )
        if snapshot.pending:
            return cls(ui.Tone.WARNING, "behind", "Behind: its state changed and the message has not been redrawn yet.")
        if snapshot.report is None:
            return cls(ui.Tone.WARNING, "not drawn", "Not drawn yet.")
        return cls(ui.Tone.SUCCESS, "up to date", f"Up to date. Last used {duration_text(snapshot.idle)} ago.")


def address_text(address: DependencyAddress, paths: Mapping[int, str]) -> str:
    """Name a changed value by its owner's class and, inside the tree, the owner's path."""
    if not isinstance(address, CellAddress):
        return f"topic {address}"
    owner = address.owner
    where = paths.get(id(owner))
    named = f"{type(owner).__name__}.{address.name}"
    return named if where is None else f"{named} ({RootInspection.label(where)})"


class RootInspection:
    """A message root read for people: its condition, component tree and last redraw.

    Component paths come from the runtime: ``$`` is the root component and every other path
    is dotted from its top-level child, for example ``editor.preview``. Handler keys start
    with the path of the component that owns them, so controls are attributed to the
    deepest component whose path prefixes the key. Framework keys, such as page cursors,
    belong to no component.
    """

    def __init__(self, root: MessageRoot) -> None:
        self.root = root
        self.snapshot = root.snapshot()
        self.condition = Condition.of(self.snapshot)
        self.components = dict(root.runtime.components)
        self.visible = root.runtime.visible_components
        self._paths = {id(component): path for path, component in self.components.items()}
        self.redrawn = {
            path
            for change in root.runtime.changes
            for component in change.components
            if (path := self._paths.get(id(component))) is not None
        }
        """Paths whose own state caused the last redraw."""

    @staticmethod
    def parent(path: str) -> str | None:
        if path == "$":
            return None
        return path.rsplit(".", 1)[0] if "." in path else "$"

    @staticmethod
    def depth(path: str) -> int:
        return 0 if path == "$" else path.count(".") + 1

    def name(self, path: str) -> str:
        return type(self.components[path]).__name__

    def children(self, path: str) -> list[str]:
        return [child for child in self.components if self.parent(child) == path]

    def trail(self, path: str) -> str:
        """Ancestors from the root down to ``path``, by class name."""
        names: list[str] = []
        current: str | None = path
        while current is not None:
            names.append(self.name(current))
            current = self.parent(current)
        return " › ".join(reversed(names))  # noqa: RUF001 - a breadcrumb separator

    def owner(self, handler_key: str) -> str | None:
        if handler_key.startswith("__"):
            return None
        owners = [path for path in self.components if path != "$" and handler_key.startswith(f"{path}.")]
        return max(owners, key=len, default="$")

    def controls(self) -> dict[str | None, list[str]]:
        """Delivered controls by owning path, described as ``"Label" button``."""
        found: dict[str | None, list[str]] = {}
        if self.snapshot.scene is None:
            return found
        pending = [json.loads(ui.scene.Codec.dumps(self.snapshot.scene))]
        while pending:
            value = pending.pop()
            if isinstance(value, list):
                pending.extend(reversed(value))
            elif isinstance(value, dict):
                action = value.get("action")
                if isinstance(action, str):
                    label = value.get("label") or value.get("placeholder") or action
                    found.setdefault(self.owner(action), []).append(f"“{label}” {value.get('kind', 'control')}")
                pending.extend(reversed(list(value.values())))
        return found

    def tree_row(self, path: str, controls: Mapping[str | None, list[str]]) -> ui.TextLike:
        marks: list[str] = []
        if path not in self.visible:
            marks.append("hidden")
        if count := len(controls.get(path, ())):
            marks.append(f"{count} control{'s' if count != 1 else ''}")
        if path in self.redrawn:
            marks.append("redrawn last")
        depth = self.depth(path)
        indent = "\u2003" * (depth - 1) + "└ " if depth else ""
        suffix = f" · {', '.join(marks)}" if marks else ""
        if path == "$":
            return ui.md(t"**{self.name(path)}**{suffix}")
        return ui.md(t"{indent}**{self.name(path)}** `{path}`{suffix}")

    @staticmethod
    def label(path: str) -> str:
        return "root" if path == "$" else path

    def last_redraw(self, path: str | None = None) -> list[str]:
        """Why the delivered tree last redrew, optionally only the reasons touching ``path``."""
        changes = self.root.runtime.changes
        if not changes:
            return ["Redrawn without a state change, such as a page turn or a refresh."]
        lines: list[str] = []
        for change in changes:
            paths = [self._paths[id(component)] for component in change.components if id(component) in self._paths]
            if path is not None and path not in paths:
                continue
            what = ", ".join(address_text(address, self._paths) for address in change.addresses)
            cause = f"{what} changed" if what else "A full redraw was requested"
            target = f"{', '.join(map(self.label, paths))} redrew" if paths else "everything redrew"
            lines.append(f"{cause}, so {target}.")
        if path is not None and not lines:
            return ["Not redrawn for its own state; it was reused or redrawn with its parent."]
        return list(dict.fromkeys(lines))

    def layout(self) -> list[str]:
        report = self.snapshot.report
        metrics = self.snapshot.metrics
        if report is None or metrics is None:
            return ["Not laid out yet."]
        reuse = {
            PlanReuse.EXACT: "reused the previous layout",
            PlanReuse.ALLOCATION: "reused the previous page split",
            PlanReuse.MISS: "laid out from scratch",
        }[metrics.reuse]
        limit = CompositionOptions().work_limit
        lines = [f"Planner {reuse}, using {metrics.work_used:,} of its {limit:,} steps."]
        if not report.events:
            lines.append("Everything fit as written.")
        lines.extend(f"{_SEVERITY_WORDS[event.severity]}: {event.message}" for event in report.events)
        return lines

    def summary(self) -> ui.TextLike:
        """Where the message is, who can use it and when it closes, in one paragraph."""
        snapshot = self.snapshot
        address = snapshot.address
        count = len(self.root.message_ids)
        messages = f"{count} message{'s' if count != 1 else ''}"
        if address is None:
            place: ui.TextLike = ui.plain(t"{messages}, location unknown until someone presses a control")
        elif address.ephemeral:
            place = ui.plain(t"{ui.text_link(messages, address.jump_url)}, private")
        else:
            place = ui.plain(
                t"{ui.text_link(messages, address.jump_url)} in {ui.mention(address.channel_id, kind='channel')}"
            )
        closes = (
            "never times out"
            if snapshot.expires_in is None
            else f"closes after {duration_text(snapshot.expires_in)} more idle"
        )
        return ui.plain(t"{place} · {access_text(snapshot.access)} · drawn {snapshot.generation} times · {closes}")

    def state(self, path: str) -> list[ui.TextLike]:
        """A component's own fields and what each computed value is worked out from."""
        component = self.components[path]
        try:
            model = inspect_model(component)
            lines: list[ui.TextLike] = [
                ui.md(t"`{name}` = `{_short(getattr(component, name))}`{'' if cell.assigned else ' (default)'}")
                for name, cell in model.cells.items()
                if not cell.opaque
            ]
        except Exception as error:
            return [f"Could not read its state: {type(error).__name__}: {error}"]
        labels = {
            identity: name if other is component else f"{type(other).__name__}.{name}"
            for other in self.components.values()
            for identity, name in inspect_model(other).names.items()
        }
        for name, node in model.computed.items():
            if not node.evaluated:
                lines.append(ui.md(t"`{name}` is computed, not used yet"))
                continue
            sources = ", ".join(labels.get(source, "an outside value") for source in node.sources) or "nothing"
            lines.append(ui.md(t"`{name}` is computed from {sources}"))
        return lines or ["No declared state."]

    def loading(self, path: str) -> str | None:
        report = self.root.runtime.preparation.reports.get(self.components[path])
        if report is None:
            return None
        reused = ", reused from before" if report.reused else ""
        return f"Loading took {report.elapsed * 1000:.0f}ms and {report.outcome}{reused}."


_SEVERITY_WORDS = {
    PlanSeverity.ADAPTATION: "Adjusted",
    PlanSeverity.DEGRADATION: "Simplified",
    PlanSeverity.WARNING: "Warning",
}


def _short(value: object) -> str:
    text = repr(value)
    return text if len(text) <= 80 else f"{text[:79]}…"


def access_text(access: AccessPolicy) -> ui.TextLike:
    """Who may press the controls, without exposing callback internals."""
    if isinstance(access, Everyone):
        return "anyone can use it"
    if isinstance(access, Owner):
        return ui.plain(t"only {ui.mention(access.user_id)} can use it")
    if isinstance(access, Users):
        users = ui.text.Text.join(", ", (ui.mention(user_id) for user_id in sorted(access.user_ids)))
        return ui.plain(t"{users} can use it")
    if isinstance(access, Check):
        return "a custom check decides who can use it"
    return type(access).__name__


def duration_text(seconds: float) -> str:
    total = int(seconds)
    if total < 60:
        return f"{total}s"
    if total < 3600:
        return f"{total // 60}m{total % 60:02d}s"
    return f"{total // 3600}h{total % 3600 // 60:02d}m"


def preparation(message_root: MessageRoot) -> list[str]:
    """Required loading durations, separate from layout timing and work units."""
    loading = message_root.runtime.preparation
    lines = [f"latest batch: {loading.latest.elapsed * 1000:.1f}ms (concurrent)"]
    for report in loading.reports.values():
        reused = " reused" if report.reused else ""
        lines.append(
            f"{type(report.component).__name__} at {', '.join(report.paths)}: "
            f"{report.elapsed * 1000:.1f}ms {report.outcome}{reused}"
        )
    return lines


def component_state(message_root: MessageRoot) -> dict[str, object]:
    """Declared field values for every component in the committed tree, by path.

    Opaque fields are left out: they hold collaborators, whose representations say little.
    Each component is read on its own, so one field that cannot be read does not cost the
    whole dump.
    """
    states: dict[str, object] = {}
    for path, component in message_root.runtime.components.items():
        try:
            states[path] = {
                name: getattr(component, name)
                for name, cell in inspect_model(component).cells.items()
                if not cell.opaque
            }
        except Exception as error:
            states[path] = f"<unreadable: {type(error).__name__}: {error}>"
    return states


def reactivity(message_root: MessageRoot) -> list[str]:
    """Every cell's version and every computed's current source set, resolved to names.

    Names are resolved across the whole tree rather than per component, because a computed
    may read another component's state and printing an identity would say nothing.
    """
    components = message_root.runtime.components
    # A model can be read through several components; inspect it once, outside the tree.
    component_ids = {id(component) for component in components.values()}
    namespaces = {
        id(address.owner): address.owner
        for address in message_root.observed
        if isinstance(address, CellAddress)
        and isinstance(address.owner, ui.Reactive)
        and id(address.owner) not in component_ids
    }
    snapshots = [(path, inspect_model(component), False) for path, component in components.items()]
    snapshots.extend((repr(model), inspect_model(model), True) for model in namespaces.values())
    labels = {
        identity: f"{path}.{name}" for path, snapshot, _ in snapshots for identity, name in snapshot.names.items()
    }

    lines: list[str] = []
    for path, snapshot, external in snapshots:
        lines.append(f"{path} (model)" if external else path)
        for name, cell in snapshot.cells.items():
            marks = " ".join(mark for mark, on in (("opaque", cell.opaque), ("default", not cell.assigned)) if on)
            lines.append(f"  {name} v{cell.version}{f'  [{marks}]' if marks else ''}")
        if external:
            continue
        for name, node in snapshot.computed.items():
            if not node.evaluated:
                lines.append(f"  {name} (never evaluated)")
                continue
            read = ", ".join(labels.get(source, "<external>") for source in node.sources) or "nothing"
            lines.append(f"  {name} v{node.version} <- {read}")
    return lines


def dump_lines(lines: list[str]) -> str:
    return "\n".join(lines) or "(no components)"


def presentation_state(session: ui.runtime.PresentationState) -> dict[str, object]:
    return {
        "cursors": dict(session.cursors),
        "node_values": dict(session.node_values),
    }


def members(session: SessionInspection) -> str:
    """Membership as `used/limit`, or a bare count when the session is unbounded."""
    count = len(session.members)
    return f"{count}" if session.capacity is None else f"{count}/{session.capacity}"


def dump(value: object) -> str:
    """Format diagnostic values as readable Python representations."""
    return pprint.pformat(value, width=88, sort_dicts=True) or "{}"
