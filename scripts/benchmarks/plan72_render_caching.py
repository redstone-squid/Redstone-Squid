"""Measure cold renders, unchanged output, and incremental refreshes with fixed fixtures.

Run with ``uv run python scripts/benchmarks/plan72_render_caching.py``. The benchmark uses the
Discord test adapter so it measures component expansion, planning, constructor programs and
mount preflight without network latency or a live Discord process.
"""

import asyncio
import gc
import json
import time
from dataclasses import asdict, dataclass
from typing import Any, cast, override

import squid_ui as sl
from squid_ui import Component, computed, state
from squid_ui.ext.discord import Everyone, MessageRoot
from squid_ui.ext.discord.messages.reconciliation import _DeliveryReport
from squid_ui.ext.discord.primitives import Panel, Text
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import commit_render, delivered_to, message_harness
from squid_ui.profiling import MemoryProfiler, OperationKind, PresentationStatus


class _Leaf(Component[ComponentsV2Target]):
    source: int = state(0)

    def __init__(self, *, observed: bool) -> None:
        self.observed = observed
        self.renders = 0

    @computed
    def even(self) -> bool:
        return self.source % 2 == 0

    @override
    def render(self):
        self.renders += 1
        return Text(str(self.even)) if self.observed else ()


class _Root(Component[ComponentsV2Target]):
    def __init__(self, components: int) -> None:
        self.leaves: tuple[Component[ComponentsV2Target], ...] = tuple(
            _Leaf(observed=index == 0) for index in range(components)
        )
        self.renders = 0

    @override
    def render(self):
        self.renders += 1
        return tuple(leaf.keyed(str(index)) for index, leaf in enumerate(self.leaves))


@dataclass(frozen=True, slots=True)
class RenderCachingResult:
    components: int
    cold_p95_ms: float
    unchanged_p95_ms: float
    unchanged_fraction: float
    cold_samples: int
    unchanged_samples: int


@dataclass(frozen=True, slots=True)
class ChangeScenarioResult:
    name: str
    components: int
    p50_ms: float
    p95_ms: float
    samples: int


@dataclass(frozen=True, slots=True)
class ResourcePhaseResult:
    name: str
    p50_ms: float
    p95_ms: float
    calls_per_operation: float


@dataclass(frozen=True, slots=True)
class ResourcePipelineResult:
    components: int
    samples: int
    operation_p50_ms: float
    operation_p95_ms: float
    render_passes_per_operation: float
    leaf_renders_per_operation: float
    loads_per_operation: float
    scheduler_included: bool
    planner_reuse: str
    planner_target_evaluations: int
    phases: tuple[ResourcePhaseResult, ...]


def _p95(samples: list[int]) -> int:
    ordered = sorted(samples)
    return ordered[int((len(ordered) - 1) * 0.95)]


def _percentile(samples: list[int], fraction: float) -> int:
    ordered = sorted(samples)
    return ordered[int((len(ordered) - 1) * fraction)]


def _result(name: str, components: int, samples: list[int]) -> ChangeScenarioResult:
    return ChangeScenarioResult(
        name=name,
        components=components,
        p50_ms=_percentile(samples, 0.5) / 1_000_000,
        p95_ms=_percentile(samples, 0.95) / 1_000_000,
        samples=len(samples),
    )


def _commit_candidate(message_root: MessageRoot, candidate: Any) -> PresentationStatus:
    if candidate.drawn is None:
        message_root._presenter.publication.suppress(candidate)
        return PresentationStatus.UNCHANGED
    message_root._presenter.publication.commit(
        candidate, _DeliveryReport(committable=True, written=frozenset({0}), interaction_written=False)
    )
    return PresentationStatus.WRITTEN


def _refresh(message_root: MessageRoot) -> PresentationStatus:
    render = message_root.runtime.prepare(reuse_committed=True)
    return _commit_candidate(message_root, message_root._presenter.preflight(render))


def _measure_changes(name: str, components: int, samples: int, prepare, operation) -> ChangeScenarioResult:
    operation()
    gc.collect()
    elapsed: list[int] = []
    gc_enabled = gc.isenabled()
    gc.disable()
    try:
        for index in range(samples):
            prepare(index)
            started = time.perf_counter_ns()
            operation()
            elapsed.append(time.perf_counter_ns() - started)
    finally:
        if gc_enabled:
            gc.enable()
    return _result(name, components, elapsed)


async def _measure_async_changes(
    name: str,
    components: int,
    samples: int,
    prepare,
    operation,
) -> ChangeScenarioResult:
    await operation()
    gc.collect()
    elapsed: list[int] = []
    gc_enabled = gc.isenabled()
    gc.disable()
    try:
        for index in range(samples):
            prepare(index)
            started = time.perf_counter_ns()
            await operation()
            elapsed.append(time.perf_counter_ns() - started)
    finally:
        if gc_enabled:
            gc.enable()
    return _result(name, components, elapsed)


def measure_case(
    components: int,
    *,
    cold_samples: int = 7,
    unchanged_samples: int = 50,
) -> RenderCachingResult:
    """Compare first renders with warmed refreshes whose computed output stays unchanged.

    Cold samples include commit_render but exclude owner construction and teardown. Warm
    samples change a dependency to another even value before timing render, preflight, and
    suppression. Cyclic GC is disabled only for the warm samples.
    """
    cold: list[int] = []
    for _ in range(cold_samples):
        message_root = MessageRoot(_Root(components), access=Everyone(), timeout=None)
        started = time.perf_counter_ns()
        commit_render(message_root)
        cold.append(time.perf_counter_ns() - started)
        message_root._teardown()

    root = _Root(components)
    message_root = MessageRoot(root, access=Everyone(), timeout=None)
    commit_render(message_root)
    unchanged: list[int] = []
    gc_enabled = gc.isenabled()
    gc.disable()
    try:
        for index in range(unchanged_samples):
            root.leaves[0].source = (index + 1) * 2
            started = time.perf_counter_ns()
            render = message_root.runtime.prepare(reuse_committed=True)
            candidate = message_root._presenter.preflight(render)
            assert candidate.drawn is None
            message_root._presenter.publication.suppress(candidate)
            unchanged.append(time.perf_counter_ns() - started)
    finally:
        if gc_enabled:
            gc.enable()
        message_root._teardown()

    cold_p95 = _p95(cold)
    unchanged_p95 = _p95(unchanged)
    return RenderCachingResult(
        components=components,
        cold_p95_ms=cold_p95 / 1_000_000,
        unchanged_p95_ms=unchanged_p95 / 1_000_000,
        unchanged_fraction=unchanged_p95 / cold_p95,
        cold_samples=cold_samples,
        unchanged_samples=unchanged_samples,
    )


class _ValueLeaf(Component[ComponentsV2Target]):
    value: int = state(0)

    def __init__(self, *, visible: bool) -> None:
        self.visible = visible
        self.renders = 0

    @override
    def render(self):
        self.renders += 1
        return Text(str(self.value)) if self.visible else ()


class _ValueRoot(Component[ComponentsV2Target]):
    def __init__(self, components: int, visible: int) -> None:
        self.leaves = tuple(_ValueLeaf(visible=index < visible) for index in range(components))
        self.renders = 0

    @override
    def render(self):
        self.renders += 1
        return tuple(leaf.keyed(str(index)) for index, leaf in enumerate(self.leaves))


class _BranchLeaf(Component[ComponentsV2Target]):
    alternate: bool = state(False)

    def __init__(self) -> None:
        self.renders = 0

    @override
    def render(self) -> Panel | Text:
        self.renders += 1
        if self.alternate:
            return Panel(children=(Text("alternate"),))
        return Text("primary")


class _TextLeaf(Component[ComponentsV2Target]):
    long: bool = state(False)

    def __init__(self) -> None:
        self.renders = 0

    @override
    def render(self) -> Text:
        self.renders += 1
        return Text("x" * (4_500 if self.long else 2_000)).truncate()


class _MountedChild(Component[ComponentsV2Target]):
    def __init__(self) -> None:
        self.mounts = 0
        self.unmounts = 0

    @override
    def render(self) -> Text:
        return Text("mounted")

    @override
    def on_mount(self) -> None:
        self.mounts += 1

    @override
    def on_unmount(self) -> None:
        self.unmounts += 1


class _MountingLeaf(Component[ComponentsV2Target]):
    mounted: bool = state(False)

    def __init__(self) -> None:
        self.child = _MountedChild()
        self.renders = 0

    @override
    def render(self):
        self.renders += 1
        return self.child.keyed("child") if self.mounted else Text("unmounted")


class _ResourceLeaf(Component[ComponentsV2Target]):
    key: int = state(0)

    def __init__(self) -> None:
        self.loads = 0
        self.renders = 0

    @sl.resource(pending=sl.resources.PendingMode.ATOMIC)
    async def value(self) -> str:
        self.loads += 1
        return f"resource:{self.key}"

    @override
    def render(self) -> Text:
        self.renders += 1
        status = self.value.status
        assert isinstance(status, sl.resources.Ready)
        return Text(status.value)


def _root_with_special(components: int, special: Component[ComponentsV2Target]) -> _Root:
    root = _Root(components)
    root.leaves = (special, *root.leaves[1:])
    return root


def _measure_leaf_changes(components: int, changed: int, samples: int) -> ChangeScenarioResult:
    root = _ValueRoot(components, changed)
    message_root = MessageRoot(root, access=Everyone(), timeout=None)
    commit_render(message_root)

    def prepare(index: int) -> None:
        value = index + 1
        for leaf in root.leaves[:changed]:
            leaf.value = value

    try:
        result = _measure_changes(
            f"{changed}_leaf_change", components, samples, prepare, lambda: _refresh(message_root)
        )
        assert root.renders == 1
        assert all(leaf.renders == samples + 1 for leaf in root.leaves[:changed])
        assert all(leaf.renders == 1 for leaf in root.leaves[changed:])
        return result
    finally:
        message_root._teardown()


def _measure_branch_swap(components: int, samples: int) -> ChangeScenarioResult:
    leaf = _BranchLeaf()
    root = _root_with_special(components, leaf)
    message_root = MessageRoot(root, access=Everyone(), timeout=None)
    commit_render(message_root)

    def prepare(index: int) -> None:
        leaf.alternate = index % 2 == 0

    try:
        result = _measure_changes(
            "conditional_branch_swap", components, samples, prepare, lambda: _refresh(message_root)
        )
        assert root.renders == 1
        assert leaf.renders == samples + 1
        return result
    finally:
        message_root._teardown()


def _measure_text_crossing(components: int, samples: int) -> ChangeScenarioResult:
    leaf = _TextLeaf()
    root = _root_with_special(components, leaf)
    message_root = MessageRoot(root, access=Everyone(), timeout=None)
    commit_render(message_root)

    def prepare(index: int) -> None:
        leaf.long = index % 2 == 0

    try:
        result = _measure_changes(
            "planner_text_limit_crossing", components, samples, prepare, lambda: _refresh(message_root)
        )
        assert root.renders == 1
        assert leaf.renders == samples + 1
        assert message_root._presenter.publication.plan is not None
        return result
    finally:
        message_root._teardown()


def _measure_subtree_lifecycle(components: int, samples: int) -> ChangeScenarioResult:
    leaf = _MountingLeaf()
    root = _root_with_special(components, leaf)
    message_root = MessageRoot(root, access=Everyone(), timeout=None)
    commit_render(message_root)

    def prepare(index: int) -> None:
        leaf.mounted = index % 2 == 0

    try:
        result = _measure_changes("subtree_mount_unmount", components, samples, prepare, lambda: _refresh(message_root))
        assert root.renders == 1
        assert leaf.renders == samples + 1
        assert leaf.child.mounts == (samples + 1) // 2
        assert leaf.child.unmounts == samples // 2
        return result
    finally:
        message_root._teardown()


async def _measure_resource_resolution(components: int, samples: int) -> ChangeScenarioResult:
    leaf = _ResourceLeaf()
    root = _root_with_special(components, leaf)
    message_root = MessageRoot(root, access=Everyone(), timeout=None)
    await message_root.send(delivered_to(message_harness()))

    def prepare(index: int) -> None:
        leaf.key = index + 1

    async def operation() -> PresentationStatus:
        candidate = await message_root._presenter.stage_loaded(preflight=True, reuse_committed=True)
        return _commit_candidate(message_root, candidate)

    try:
        result = await _measure_async_changes("atomic_resource_resolution", components, samples, prepare, operation)
        assert root.renders == 1
        assert leaf.loads == samples + 1
        assert leaf.renders == samples + 2
        return result
    finally:
        message_root._teardown()


async def measure_resource_pipeline(
    components: int = 1_000,
    *,
    samples: int = 50,
) -> ResourcePipelineResult:
    """Break atomic refreshes into runtime, settlement, planning, and rendering phases.

    Instrumented samples are intentionally separate from the headline latency samples. The
    benchmark invokes the mount pipeline directly, so scheduler queueing and debounce latency
    are excluded. Phase spans can nest, so their durations must not be summed to estimate
    total operation time.
    """
    leaf = _ResourceLeaf()
    root = _root_with_special(components, leaf)
    message_root = MessageRoot(root, access=Everyone(), timeout=None)
    await message_root.send(delivered_to(message_harness()))
    profiler = MemoryProfiler(recent=samples, slow=0, failed=0, deadline_misses=0)
    operations: list[int] = []
    phase_samples: dict[str, list[int]] = {}
    phase_calls: dict[str, int] = {}
    starting_renders = leaf.renders
    starting_loads = leaf.loads
    planner_reuse: set[str] = set()
    planner_target_evaluations: set[int] = set()

    try:
        for index in range(samples):
            leaf.key = index + 1
            started = time.perf_counter_ns()
            with profiler.operation(OperationKind.REFRESH, name="atomic_resource_pipeline") as operation:
                candidate = await message_root._presenter.stage_loaded(
                    profile=operation,
                    preflight=True,
                    reuse_committed=True,
                )
                with operation.span("commit"):
                    _commit_candidate(message_root, candidate)
            operations.append(time.perf_counter_ns() - started)

        traces = tuple(trace for trace in profiler.snapshot().recent if trace.name == "atomic_resource_pipeline")
        assert len(traces) == samples
        for trace in traces:
            per_operation: dict[str, int] = {}
            for span in trace.spans:
                if span.name == "planner":
                    attributes = {attribute.key: attribute.value for attribute in span.attributes}
                    planner_reuse.add(str(attributes["reuse"]))
                    planner_target_evaluations.add(int(cast(int, attributes["target_evaluations"])))
                if span.name not in {
                    "runtime_render",
                    "resource_settle.atomic",
                    "preflight",
                    "planner",
                    "renderer",
                    "commit",
                }:
                    continue
                per_operation[span.name] = per_operation.get(span.name, 0) + round(span.duration * 1_000_000_000)
                phase_calls[span.name] = phase_calls.get(span.name, 0) + 1
            for name, duration in per_operation.items():
                phase_samples.setdefault(name, []).append(duration)

        phases = tuple(
            ResourcePhaseResult(
                name=name,
                p50_ms=_percentile(durations, 0.5) / 1_000_000,
                p95_ms=_percentile(durations, 0.95) / 1_000_000,
                calls_per_operation=phase_calls[name] / samples,
            )
            for name, durations in sorted(phase_samples.items())
        )
        return ResourcePipelineResult(
            components=components,
            samples=samples,
            operation_p50_ms=_percentile(operations, 0.5) / 1_000_000,
            operation_p95_ms=_percentile(operations, 0.95) / 1_000_000,
            render_passes_per_operation=phase_calls["runtime_render"] / samples,
            leaf_renders_per_operation=(leaf.renders - starting_renders) / samples,
            loads_per_operation=(leaf.loads - starting_loads) / samples,
            scheduler_included=False,
            planner_reuse=planner_reuse.pop() if len(planner_reuse) == 1 else "mixed",
            planner_target_evaluations=(
                planner_target_evaluations.pop()
                if len(planner_target_evaluations) == 1
                else max(planner_target_evaluations)
            ),
            phases=phases,
        )
    finally:
        message_root._teardown()


async def measure_change_scenarios(
    components: int = 1_000,
    *,
    samples: int = 50,
) -> tuple[ChangeScenarioResult, ...]:
    """Measure representative warmed changes through the mocked mount pipeline."""
    return (
        _measure_leaf_changes(components, 1, samples),
        _measure_leaf_changes(components, 10, samples),
        _measure_branch_swap(components, samples),
        _measure_text_crossing(components, samples),
        await _measure_resource_resolution(components, samples),
        _measure_subtree_lifecycle(components, samples),
    )


def main() -> None:
    unchanged = [measure_case(components) for components in (1, 100, 1_000)]
    changes = asyncio.run(measure_change_scenarios())
    resource_pipeline = asyncio.run(measure_resource_pipeline())
    print(
        json.dumps(
            {
                "unchanged": [asdict(result) for result in unchanged],
                "changes": [asdict(result) for result in changes],
                "resource_pipeline": asdict(resource_pipeline),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
