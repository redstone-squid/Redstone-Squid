"""Load a component tree until it can render without waiting.

A component tree is not ready to plan while any instance still owes ``on_load`` or
an atomic resource it read is pending. Loading proceeds in tiers: render a discovery
tree that defers unloaded children, load what it deferred, settle the atomic resources
it read, and render again. Each render can uncover the next tier, so a pass limit
bounds deeply nested loads as well as cycles.
"""

from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping, Sequence
from contextlib import ExitStack, asynccontextmanager
from typing import Any

from squid_reactivity.operations import OperationExecution
from squid_reactivity.resources import AsyncBinding, PendingMode, abandon_superseded_loads
from squid_ui.authoring.semantic import ComponentPlacement, LayoutNode, Stack
from squid_ui.errors import LayoutInvariantError
from squid_ui.paths import ROOT, ComponentPath
from squid_ui.profiling import NOOP_OPERATION, AttributeValue, OperationRecorder
from squid_ui.resources import UIResource
from squid_ui.runtime.definition import AnyComponent
from squid_ui.runtime.preparation import ComponentPreparation, needs_load
from squid_ui.runtime.tasks import anyio, unwrap_single_error
from squid_ui.runtime.tree import ComponentTree

MAX_LOAD_PASSES = 16
"""Discovery passes allowed per load. Failed loads are not retried within one load.

Very deep finite trees can exceed this bound as well as recursive loading. The runtime
also uses this bound for explicit resources after delivery.
"""


@asynccontextmanager
async def prepare_delivery_reads(bindings: Sequence[AsyncBinding[object]]) -> AsyncGenerator[None]:
    """Overlap opted-in operation reads with delivery and release reservations on exit."""
    with ExitStack() as reservations:
        reads = []
        for binding in bindings:
            if isinstance(binding, OperationExecution) and binding.preparation is not None and binding.pending:
                fetch = reservations.enter_context(binding.preparation.reserve())
                if fetch is not None:
                    reads.append(fetch)
        if not reads:
            yield
            return
        with unwrap_single_error():
            async with anyio.create_task_group() as tasks:
                for fetch in reads:
                    tasks.start_soon(fetch)
                try:
                    yield
                finally:
                    tasks.cancel_scope.cancel()


async def settle_bindings(bindings: Sequence[AsyncBinding[object]], *, visible: bool = False) -> None:
    """Settle one tier of async bindings concurrently.

    A resource load superseded while it runs is cancelled rather than left to finish.
    Operation executions share the AsyncBinding interface but never restart implicitly.
    """

    async def resolve(binding: AsyncBinding[object]) -> None:
        progress = binding.progress if visible and isinstance(binding, UIResource) else None
        if progress is None or not progress.delays:
            await binding.resolve()
            return

        async def indicate() -> None:
            start = anyio.current_time()
            for delay in sorted(progress.delays):
                await anyio.sleep_until(start + delay)
                if binding.pending and progress.elapsed < delay:
                    progress.elapsed = delay

        # A fast read cancels the timer before any indicator can be drawn.
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(indicate)
            await binding.resolve()
            tasks.cancel_scope.cancel()

    with abandon_superseded_loads(anyio.CancelScope):
        if len(bindings) == 1:
            await resolve(bindings[0])
            return
        async with anyio.create_task_group() as tasks:
            for binding in bindings:
                tasks.start_soon(resolve, binding)


def _empty_region(node: LayoutNode[Any, Any]) -> bool:
    return isinstance(node, Stack | ComponentPlacement) and all(_empty_region(child) for child in node.children)


async def load_until_renderable(
    root: AnyComponent,
    render: Callable[[], ComponentTree[Any, Any]],
    preparation: ComponentPreparation,
    *,
    before_load: Callable[[], Awaitable[object]] | None = None,
    cached_atomic: Callable[[], Sequence[AsyncBinding[object]]] = tuple,
    profile: OperationRecorder = NOOP_OPERATION,
) -> ComponentTree[Any, Any]:
    """Run ``on_load`` hooks and atomic resources until ``render`` returns a complete tree.

    ``render`` must defer children for which ``needs_load`` is true. Siblings in one tier
    load concurrently. Completed hooks do not run again; failed ones stay eligible to retry.
    ``cached_atomic`` may name atomic bindings that can settle before rendering at all.

    ``before_load`` runs once before the first hook or atomic read, if either is needed.

    Raises:
        LayoutInvariantError: Loading did not settle within ``MAX_LOAD_PASSES`` passes.
    """
    for pass_index in range(MAX_LOAD_PASSES):
        atomic, source = cached_atomic(), "cached"
        placements: Mapping[ComponentPath, AnyComponent] = {}
        if not atomic:
            # Deferral only applies below the root, so the root's own load runs here.
            if needs_load(root):
                placements = {ROOT: root}
            else:
                with profile.span("runtime_render", attributes={"pass": pass_index}):
                    tree = render()
                placements = tree.deferred_paths
                if not placements:
                    atomic, source = tree.pending_bindings(PendingMode.ATOMIC), "discovered"
                    # With no surrounding content, a delayed indicator would
                    # send an empty message. Use the frontend's normal deferral.
                    if not atomic and not tree.assets and all(_empty_region(node) for node in tree.nodes):
                        atomic = tuple(
                            binding
                            for binding in tree.async_bindings
                            if isinstance(binding, UIResource) and binding.progress is not None
                        )
                        source = "empty"
                    if not atomic:
                        return tree
        if pass_index == 0 and before_load is not None:
            await before_load()
        if placements:
            with profile.span("component_load", attributes={"count": len(placements), "pass": pass_index}):
                await preparation.prepare(placements)
            continue
        attributes: dict[str, AttributeValue] = {
            "count": len(atomic),
            "pass": pass_index,
            "source": source,
            "strategy": "direct" if len(atomic) == 1 else "task_group",
        }
        with profile.span("resource_settle.atomic", attributes=attributes):
            await settle_bindings(atomic)
    message = f"{type(root).__name__}: component and resource loading did not settle in {MAX_LOAD_PASSES} passes"
    raise LayoutInvariantError(message)
