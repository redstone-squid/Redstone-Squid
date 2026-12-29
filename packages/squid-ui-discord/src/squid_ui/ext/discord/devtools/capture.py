"""Detach a bounded diagnostic frame from the last delivered message."""

import inspect
import json
from dataclasses import asdict, dataclass
from functools import partial
from pathlib import Path
from typing import Self

from squid_reactivity.diagnostics import inspect_model
from squid_ui.ext.discord.devtools.presentation import RootInspection
from squid_ui.ext.discord.limits import LIMITS
from squid_ui.interactions.scope import ScopedHandler
from squid_ui.paths import ROOT, ComponentPath, path_text
from squid_ui.profiling import RuntimeSnapshot


@dataclass(frozen=True, slots=True)
class ComponentInfo:
    path: ComponentPath
    name: str
    parent: ComponentPath | None
    visible: bool
    fields: dict[str, str]
    dependencies: dict[str, list[str]]
    controls: dict[str, str]
    redraw: list[str]
    loading: str | None
    source: str | None


@dataclass(frozen=True, slots=True)
class Operation:
    key: str
    name: str
    kind: str
    outcome: str
    milliseconds: float
    spans: list[tuple[str, float]]
    writes: int
    delivery: str | None

    @classmethod
    def recent(cls, snapshot: RuntimeSnapshot, root_id: str) -> list[Self]:
        traces = {
            trace.trace_id: trace
            for batch in (snapshot.recent, snapshot.failed, snapshot.slow, snapshot.deadline_misses)
            for trace in batch
            if any(a.key == "message_root_id" and a.value == root_id for span in trace.spans for a in span.attributes)
        }
        return [
            cls(
                str(trace.trace_id),
                trace.name,
                trace.operation.value,
                trace.result.dispatch.disposition if trace.result.dispatch else trace.result.status,
                round(trace.duration * 1000, 2),
                [(span.name, round(span.duration * 1000, 2)) for span in trace.spans[:40]],
                sum(span.name == "discord_write" for span in trace.spans),
                trace.result.dispatch.presentation if trace.result.dispatch else trace.result.presentation,
            )
            for trace in sorted(traces.values(), key=lambda t: t.started, reverse=True)[:30]
        ]


@dataclass(frozen=True, slots=True)
class Inspection:
    """One generation. Local fixtures may include values and source locations."""

    generation: int
    condition: str
    components: list[ComponentInfo]
    budget: dict[str, tuple[int, int]]
    layout: list[str]
    offers: list[tuple[str, str]]
    activity: list[Operation]
    suppressed: int
    format: str = "squid-inspection/1"

    @staticmethod
    def _source(value: object) -> str | None:
        if isinstance(value, ScopedHandler):
            value = value.callback
        if isinstance(value, partial):
            value = value.func
        if not callable(value):
            return None
        try:
            file = inspect.getsourcefile(value)
            if file:
                location = Path(file).resolve().relative_to(Path.cwd())
                return f"{location}:{inspect.getsourcelines(value)[1]}"
        except OSError, TypeError, ValueError:
            return None
        return None

    @classmethod
    def capture(cls, inspection: RootInspection, *, local: bool = False) -> Self:
        root = inspection.root
        plan = root.plan
        snapshot = inspection.snapshot
        components = []
        models = {path: inspect_model(component) for path, component in inspection.components.items()}
        labels = {
            identity: f"{path}.{name}" for path, model in models.items() for identity, name in model.names.items()
        }
        controls: dict[ComponentPath, dict[str, str]] = {}
        for key in snapshot.handler_keys:
            owner = inspection.owner(key) or ROOT
            binding = plan.bindings.get(key) if plan else None
            source = cls._source(binding.handler) if local and binding else None
            controls.setdefault(owner, {})[key] = source or ""
        for path, component in inspection.components.items():
            model = models[path]
            fields = {}
            for name, cell in model.cells.items():
                if cell.opaque:
                    continue
                try:
                    fields[name] = repr(getattr(component, name))[:1000] if local else "Withheld"
                except Exception:
                    fields[name] = "Unavailable"
            dependencies = {
                name: [labels.get(source, "external") for source in node.sources]
                for name, node in model.computed.items()
                if node.evaluated
            }
            components.append(
                ComponentInfo(
                    path,
                    inspection.name(path),
                    inspection.parent(path),
                    path in inspection.visible,
                    fields,
                    dependencies,
                    controls.get(path, {}),
                    inspection.last_redraw(path),
                    inspection.loading(path),
                    cls._source(type(component)) if local else None,
                )
            )
        limits = getattr(root.target.limits, "capacities", LIMITS.capacities)
        return cls(
            snapshot.generation,
            inspection.condition.word,
            components,
            {str(axis): (plan.cost.get(axis), limit) for axis, limit in limits.items()} if plan else {},
            inspection.layout(),
            [(path_text(identity.path), choice) for identity, choice in plan.report.selected_offers] if plan else [],
            Operation.recent(root.profiler.snapshot(), root.id),
            snapshot.suppressed,
        )

    def export(self) -> bytes:
        """Keep structure and timings. Keys, paths and planner messages can contain user input."""
        data = asdict(self)
        paths = {node.path: f"component-{n}" for n, node in enumerate(self.components)}
        for node in data["components"]:
            node.update(
                path=paths[node["path"]],
                parent=paths.get(node["parent"]),
                fields=dict.fromkeys(node["fields"], "Withheld"),
                controls={f"control-{n}": "" for n in range(len(node["controls"]))},
                source=None,
                redraw=[],
                dependencies={},
                loading=None,
            )
        data.update(layout=[], offers=[])
        for i, operation in enumerate(data["activity"]):
            operation.update(key=str(i), name=operation["kind"], spans=[])
        return json.dumps(data, ensure_ascii=False, indent=2).encode()
