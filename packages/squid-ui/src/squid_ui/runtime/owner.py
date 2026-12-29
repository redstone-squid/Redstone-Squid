"""Frontend-neutral owner of a reactive component tree."""

import asyncio
import logging
from collections import deque
from collections.abc import Awaitable, Callable, Iterable, Mapping
from contextvars import ContextVar
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from squid_reactivity.resources import AsyncBinding, PendingMode
from squid_reactivity.subscriptions import Subscriptions
from squid_reactivity.topics import DependencyAddress
from squid_ui import chrome
from squid_ui._placements import PlacementScopes
from squid_ui.authoring.semantic import Document
from squid_ui.content.text import current_localization
from squid_ui.context_keys import ContextKey
from squid_ui.errors import LayoutInvariantError
from squid_ui.paths import ComponentPath
from squid_ui.presentation_state import PresentationState, RevealsConsumed
from squid_ui.profiling import NOOP_OPERATION, OperationRecorder
from squid_ui.runtime.async_bindings import async_render_policy
from squid_ui.runtime.definition import AnyComponent, Component
from squid_ui.runtime.expansion import render_component_tree
from squid_ui.runtime.lifecycle import ComponentLifecycle
from squid_ui.runtime.loading import MAX_LOAD_PASSES, load_until_renderable, settle_bindings
from squid_ui.runtime.preparation import ComponentPreparation, needs_load
from squid_ui.runtime.render_cache import RenderCache
from squid_ui.runtime.services import ServiceFailure, UIExecutionHost
from squid_ui.runtime.services.lifecycle import ServiceLifecycle
from squid_ui.runtime.tasks import anyio
from squid_ui.runtime.tree import ComponentTree
from squid_ui.selectors.source import QueryRoot
from squid_ui.target_types import RenderTarget

logger = logging.getLogger(__name__)
_SETTLING: ContextVar[object | None] = ContextVar("squid_ui_settling_runtime", default=None)


@dataclass(slots=True)
class RenderCandidate[RenderTargetT: RenderTarget = RenderTarget]:
    """A prospective tree and its subscriptions, settled once after delivery.

    Obtain one with ``runtime.prepare()`` or ``runtime.load()``, then pass it to
    ``runtime.commit`` or ``runtime.discard``. Changes during delivery remain pending
    after commit. Discovery and terminal candidates can only be discarded. Superseding
    or finishing the runtime discards outstanding candidates.
    """

    tree: ComponentTree[RenderTargetT]
    revision: int
    terminal: bool = False
    settled: bool = False
    """Whether the runtime has committed, discarded, or superseded this candidate."""


@dataclass(frozen=True, slots=True)
class Invalidation:
    """One reason the tree had to render again.

    Reactive changes name the addresses that moved and the components that read them.
    An explicit ``invalidate()`` has no addresses, and no components when it covers the
    whole tree, as does a change no rendered component accounts for.
    """

    addresses: tuple[DependencyAddress, ...]
    components: tuple[AnyComponent, ...]
    revision: int


_INVALIDATION_HISTORY = 32
"""Invalidations kept between commits; a burst of writes is summarised by its latest."""


class ComponentRuntime[RenderTargetT: RenderTarget = RenderTarget]:
    """Track one component tree as its state changes and new layouts are delivered.

    The runtime keeps the last delivered tree separate from a candidate render.
    This lets the frontend attempt planning and delivery without mounting new
    components or stopping old services before the user sees the replacement.

    The frontend drives the lifetime:

    - load returns a candidate once on_load hooks and atomic resources have settled;
      prepare returns one immediately. Both reuse unchanged component results.
    - After delivery, commit the candidate to adopt its tree and run lifecycle hooks,
      or discard it if delivery failed.
    - After commit, settle_visible can drive redraws for explicit resources.
    - finish unmounts the tree and requests service cancellation; wait_services waits
      for cleanup to finish. Closure is permanent, even if an unmount hook fails.

    Preparing renders, claiming components, and changing context require an open runtime.
    Invalidation after closure is ignored so late notifications and cleanup cannot schedule
    another render. Capture any terminal render before calling finish.

    Delivery and when to load belong to the frontend. Presentation
    state, such as selected pages, is retained here for subsequent planning calls.
    """

    def __init__(
        self,
        root: Component[RenderTargetT],
        *,
        presentation: PresentationState | None = None,
        on_invalidate: Callable[[], None] | None = None,
        on_reactive_invalidate: Callable[[DependencyAddress], None] | None = None,
        context: Mapping[ContextKey[Any], object] | None = None,
        execution_host: UIExecutionHost | None = None,
        on_service_error: ServiceFailure | None = None,
    ) -> None:
        self.preparation = ComponentPreparation()
        self.queries = QueryRoot()
        self.root = root
        self._services = ServiceLifecycle(execution_host, on_service_error)
        self._lifecycle = ComponentLifecycle(self._services)
        self._claimed: set[AnyComponent] = set()
        self.claim(root)
        self.presentation = presentation if presentation is not None else PresentationState()
        self.on_invalidate = on_invalidate
        self.on_reactive_invalidate = on_reactive_invalidate
        self.subscriptions = Subscriptions(self._reactive_changed)
        self._context = dict(context or {})
        self._context.setdefault(chrome.localization, current_localization())
        self._context_view = MappingProxyType(self._context)
        self._cache = RenderCache[RenderTargetT]()
        self._settlement_wake: asyncio.Event | None = None
        self._staged: RenderCandidate[RenderTargetT] | None = None
        self.revision = 0
        """Which render inputs the next render would see; a render captures it and `commit`
        compares against it. Not component state alone -- anything a render reads and a later
        commit could invalidate moves it, including a shared cell another owner wrote."""
        self.dirty = True
        """Whether the committed tree is behind the inputs a fresh render would read."""
        self._invalidations: deque[Invalidation] = deque(maxlen=_INVALIDATION_HISTORY)
        self.changes: tuple[Invalidation, ...] = ()
        """What the committed tree caught up with since the commit before it. Empty when
        it was redrawn without new inputs, such as for a page turn or an explicit refresh."""

    @property
    def placements(self) -> PlacementScopes:
        return self.presentation.placements

    @property
    def closed(self) -> bool:
        """Whether finish has begun; service cleanup may still be running."""
        return self._lifecycle.closed

    def _require_open(self) -> None:
        if self.closed:
            message = "component runtime is closed"
            raise RuntimeError(message)

    @property
    def staged(self) -> RenderCandidate[RenderTargetT] | None:
        """The latest prepared candidate, until it is committed or discarded."""
        return self._staged

    @property
    def context(self) -> Mapping[ContextKey[Any], object]:
        """Live read-only root bindings. Use ``set_context`` to replace a value and invalidate."""
        return self._context_view

    @property
    def components(self) -> Mapping[ComponentPath, AnyComponent]:
        """Live read-only placements in the committed tree, cleared by ``finish``."""
        return self._lifecycle.components

    @property
    def visible_components(self) -> Mapping[ComponentPath, AnyComponent]:
        """Placements present in the last successfully delivered interface."""
        return self._lifecycle.visible

    def _reactive_changed(self, address: DependencyAddress) -> None:
        if self.closed or self._cache.instances.assigning:
            return
        self.invalidate_address(address)
        if self.on_reactive_invalidate is not None:
            self.on_reactive_invalidate(address)

    def claim(self, component: AnyComponent) -> None:
        """Associate a discovered instance with this runtime until its last use ends."""
        self._require_open()
        if component._runtime is not None and component._runtime is not self:
            message = "a component instance cannot belong to multiple runtimes"
            raise LayoutInvariantError(message)
        component._runtime = self
        self._claimed.add(component)

    def _release_unused_claims(self, retained: set[AnyComponent]) -> None:
        retained.add(self.root)
        for component in self._claimed - retained:
            component._detach(self)
        self._claimed.intersection_update(retained)
        for component in self.preparation.reports.keys() - retained:
            del self.preparation.reports[component]

    def _stage(self, tree: ComponentTree[RenderTargetT], *, terminal: bool) -> RenderCandidate[RenderTargetT]:
        if (
            self._staged is not None
            and self._staged.tree is tree
            and self._staged.revision == self.revision
            and self._staged.terminal == terminal
        ):
            return self._staged
        if self._staged is not None:
            self._settle(self._staged, release=False)
        self._release_unused_claims(set(self.components.values()) | set(tree.components.values()) | set(tree.deferred))
        self.subscriptions.stage(tree.observations)
        self._staged = RenderCandidate(tree, self.revision, terminal)
        return self._staged

    def commit(
        self,
        candidate: RenderCandidate[RenderTargetT],
        *,
        visible: Iterable[ComponentPath] | None = None,
        document: Document[RenderTargetT] | None = None,
    ) -> ExceptionGroup[Exception] | None:
        """Adopt a delivered candidate's tree and return lifecycle errors to report after publication.

        Args:
            candidate: The staged candidate that was delivered.
            visible: The placements the delivered message shows; all of them by default.
            document: The planned document, used to answer selector queries by placement.
        """
        self._require_staged(candidate)
        if candidate.terminal:
            message = "a terminal render cannot be committed"
            raise LayoutInvariantError(message)
        tree = candidate.tree
        if tree.deferred or tree.suspended:
            message = "a discovery render cannot be committed"
            raise LayoutInvariantError(message)
        paths = frozenset(tree.components if visible is None else visible)
        if paths - tree.components.keys():
            message = "visible placements must belong to the delivered component tree"
            raise LayoutInvariantError(message)
        candidate.settled = True
        self._staged = None
        try:
            self.subscriptions.commit()
        except ExceptionGroup as error:
            # The delivered tree already owns its new subscriptions.
            self._lifecycle.failures.errors.append(error)
        self._commit_tree(tree, rendered_revision=candidate.revision, visible=paths, document=document)
        return self._lifecycle.failures.take()

    def discard(self, candidate: RenderCandidate[RenderTargetT]) -> None:
        """Release a candidate's prospective reads while retaining the delivered tree's reads."""
        self._require_staged(candidate)
        self._settle(candidate, release=True)

    def _require_staged(self, candidate: RenderCandidate[RenderTargetT]) -> None:
        if candidate.settled or self._staged is not candidate:
            message = "render candidate already settled or superseded"
            raise LayoutInvariantError(message)

    def _settle(self, candidate: RenderCandidate[RenderTargetT], *, release: bool) -> None:
        """Drop the staged candidate without adopting it; ``release`` also frees its claims."""
        candidate.settled = True
        self._staged = None
        try:
            self.subscriptions.discard()
        finally:
            if release:
                self.placements.retain(self.components)
                self._release_unused_claims(set(self.components.values()))
                self._cache.abandon()

    def invalidate(self, component: AnyComponent | None = None, *, check_dependencies: bool = False) -> None:
        """Declare the render inputs moved, so anything rendered before now is stale."""
        self._invalidate_components(
            () if component is None else (component,),
            force_all=component is None,
            check_dependencies=check_dependencies,
            addresses=(),
        )

    def invalidate_addresses(self, addresses: Iterable[DependencyAddress]) -> None:
        """Invalidate only component snapshots that observed any of the addresses."""
        if self.closed:
            return
        requested = set(addresses)
        if not requested:
            return
        active = set(self.subscriptions.subscribed_addresses) | self._cache.tree_observations()
        relevant = active & requested
        if not relevant:
            return

        matched, covered = self._cache.observing(relevant)
        self._invalidate_components(matched, force_all=not covered, check_dependencies=True, addresses=tuple(relevant))

    def invalidate_address(self, address: DependencyAddress) -> None:
        """Invalidate component snapshots that observed the address."""
        self.invalidate_addresses((address,))

    def _invalidate_components(
        self,
        components: Iterable[AnyComponent],
        *,
        force_all: bool,
        check_dependencies: bool,
        addresses: tuple[DependencyAddress, ...],
    ) -> None:
        """Record one invalidation revision for a component set."""
        if self.closed:
            return
        components = tuple(components)
        self.revision += 1
        self.dirty = True
        self._invalidations.append(Invalidation(addresses, () if force_all else components, self.revision))
        self._cache.invalidate(components, force_all=force_all, check_dependencies=check_dependencies)
        if self._settlement_wake is not None:
            self._settlement_wake.set()
        if self.on_invalidate is not None:
            self.on_invalidate()

    def set_context[ValueT](self, key: ContextKey[ValueT], value: ValueT) -> None:
        """Replace one root context value for subsequent renders."""
        self._require_open()
        self._context[key] = value
        self.invalidate()

    def prepare(
        self,
        *,
        defer: Callable[[AnyComponent], bool] | None = None,
        reuse_committed: bool = False,
        terminal: bool = False,
    ) -> RenderCandidate[RenderTargetT]:
        """Prepare a tree for the frontend to plan and deliver.

        A new candidate supersedes the pending one. The delivered tree stays
        subscribed until adoption. A discovery pass with deferred components or
        pending atomic resources can be superseded after loading. A terminal
        candidate describes the final view during shutdown.
        """
        self._require_open()
        try:
            tree = self._render(defer=defer, reuse_committed=reuse_committed)
            self._require_open()
            if not terminal:
                self._validate_execution_host(tree)
            return self._stage(tree, terminal=terminal)
        except BaseException:
            self._cache.abandon()
            retained = set(self.components.values())
            if self._staged is not None:
                retained.update(self._staged.tree.components.values())
                retained.update(self._staged.tree.deferred)
            self._release_unused_claims(retained)
            raise

    async def load(
        self,
        *,
        reuse_committed: bool = False,
        before_load: Callable[[], Awaitable[object]] | None = None,
        profile: OperationRecorder = NOOP_OPERATION,
    ) -> RenderCandidate[RenderTargetT]:
        """Load components and atomic resources, then return a candidate ready to plan.

        Each discovery render supersedes the previous candidate; the candidate is discarded
        if loading fails. Hook side effects are not rolled back. See ``load_until_renderable``.
        """
        self._require_open()
        candidate: RenderCandidate[RenderTargetT] | None = None

        def render() -> ComponentTree[RenderTargetT]:
            nonlocal candidate
            candidate = self.prepare(defer=needs_load, reuse_committed=reuse_committed)
            return candidate.tree

        try:
            await load_until_renderable(
                self.root,
                render,
                self.preparation,
                before_load=before_load,
                cached_atomic=self._cache.pending_atomic_resources,
                profile=profile,
            )
        except BaseException:
            if candidate is not None and not candidate.settled:
                self.discard(candidate)
            raise
        assert candidate is not None, "a renderable tree comes from a render"
        return candidate

    @property
    def settling(self) -> bool:
        """Whether the current task is resolving this runtime's visible bindings."""
        return _SETTLING.get() is self

    async def settle_visible(
        self,
        *,
        writable: Callable[[], bool],
        redraw: Callable[[], Awaitable[bool]],
        profile: OperationRecorder = NOOP_OPERATION,
    ) -> bool:
        """Resolve explicit resources after commit while the frontend owns delivery.

        A redraw must commit the latest tree or return False to stop delivery.
        Return False if the frontend should keep a refresh pending. Changes already
        pending on entry remain the responsibility of the normal refresh loop.
        """
        for pass_index in range(MAX_LOAD_PASSES + 1):
            tree = self._cache.committed
            if tree is None or self.dirty:
                return True
            bindings = tree.pending_bindings(PendingMode.EXPLICIT)
            if not bindings:
                return True
            if pass_index == MAX_LOAD_PASSES:
                break
            can_write = writable()
            if not can_write:
                bindings = tuple(
                    binding for binding in bindings if async_render_policy(binding).settle_without_delivery
                )
                if not bindings:
                    return False
            with profile.span("resource_settle.visible", attributes={"count": len(bindings), "pass": pass_index}):
                if not await self._settle_pass(bindings, redraw if can_write else None):
                    return False
        logger.error(
            "%s: explicit async bindings did not settle in %s passes", type(self.root).__name__, MAX_LOAD_PASSES
        )
        return False

    async def _settle_pass(
        self, bindings: tuple[AsyncBinding[object], ...], redraw: Callable[[], Awaitable[bool]] | None
    ) -> bool:
        wake = asyncio.Event()
        # A completed region can repaint even when the remaining siblings
        # only expose a final result. Capture the policy before resolution.
        progress = any(async_render_policy(binding).reconcile_while_pending for binding in bindings)
        done = False

        async def resolve() -> None:
            nonlocal done
            try:
                with _SETTLING.set(self):
                    await settle_bindings(bindings, visible=True)
            finally:
                done = True
                wake.set()

        self._settlement_wake = wake
        try:
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(resolve)
                while redraw is not None:
                    await wake.wait()
                    wake.clear()
                    while self.dirty and (done or progress):
                        if not await redraw():
                            # Stop painting, but let already requested work finish.
                            return False
                    if done:
                        break
        finally:
            self._settlement_wake = None
        return redraw is not None

    def _render(
        self, *, defer: Callable[[AnyComponent], bool] | None, reuse_committed: bool
    ) -> ComponentTree[RenderTargetT]:
        if not self.dirty and not reuse_committed:
            # A direct render is an explicit request to sample inputs outside the reactive graph.
            # Mounted scheduler paths opt into the committed fast path after recording their cause.
            self.revision += 1
            self.dirty = True
            self._cache.require_full_render()
        if reuse_committed and (tree := self._cache.reusable_tree(self.revision, dirty=self.dirty)) is not None:
            return tree
        tree = render_component_tree(
            self.root,
            runtime=self,
            context=self._context,
            defer=defer,
            incremental=self._cache.expansion(),
        )
        return self._cache.rendered_tree(tree, self.revision, prefer_committed=reuse_committed)

    def _validate_execution_host(self, tree: ComponentTree[RenderTargetT]) -> None:
        # A host can close between renders, including while a candidate waits for delivery.
        if any(component._owned_services is not None for component in tree.components.values()):
            self._services.validate()

    def _commit_tree(
        self,
        tree: ComponentTree[RenderTargetT],
        *,
        rendered_revision: int,
        visible: frozenset[ComponentPath],
        document: Document[RenderTargetT] | None,
    ) -> None:
        """Reconcile lifecycle after the candidate has adopted its subscriptions."""
        desired = {path: tree.components[path] for path in visible}
        self._lifecycle.hide_removed(desired)
        if self.closed:
            return
        self._cache.instances.deliver(tree.components)
        previous = self._cache.committed
        if tree is not previous:
            # Splices preserve the topology token when no placements changed.
            # Compare at delivery so a tree never has to retain removed instances.
            topology_changed = previous is None or tree._topology is not previous._topology
            if topology_changed:
                self._lifecycle.reconcile(tree.components)
                if self.closed:
                    return
            self._release_unused_claims(set(tree.components.values()))
            self._cache.adopt(tree, topology_changed=topology_changed)
            self.placements.retain(tree.components)
        self.queries.publish(tree.with_query_nodes(document.children) if document is not None else tree)
        self._lifecycle.show_added(desired)
        if self.closed:
            return
        if self.revision == rendered_revision:
            self._cache.remember(tree, self.revision)
        self.dirty = self.revision != rendered_revision
        # Later invalidations arrived during delivery and belong to the next commit.
        self.changes = tuple(change for change in self._invalidations if change.revision <= rendered_revision)
        later = [change for change in self._invalidations if change.revision > rendered_revision]
        self._invalidations.clear()
        self._invalidations.extend(later)

    def check_service_wait(self) -> None:
        """Reject a caller whose own service run would be included in shutdown."""
        self._services.check_wait()

    async def wait_services_ready(self) -> None:
        """Wait for the mounted services to finish setup.

        This covers the runs mounted when the call begins. If setup fails, the error is
        raised and the remaining services keep running. Call this outside delivery locks
        so setup can use the frontend while you wait.
        """
        await self._services.wait_ready()

    async def wait_services(self, *, allow_reentry: bool = False) -> None:
        """Wait for services removed from the tree to finish cleaning up.

        Call this outside delivery locks: cleanup may need to use the frontend too.

        Args:
            allow_reentry: Let a service call this during its own cleanup and return
                immediately. Frontends use this when cleanup triggers another frontend
                operation; the outer caller or host waits for the service to finish.
                The default raises an error if a service tries to wait for itself.
        """
        await self._services.wait(allow_reentry=allow_reentry)

    def finish(self) -> None:
        """Permanently close the runtime and ask its services to stop.

        Repeated calls do nothing, including from unmount hooks. Closure remains final
        if a hook fails. Inspection and service waits remain available; create a new
        runtime to render again. Call ``await runtime.wait_services()`` for cleanup.
        """
        if self.closed:
            return
        self._lifecycle.close()
        self.on_invalidate = None
        self.on_reactive_invalidate = None
        # Active runs already have their own error handler until cleanup ends.
        self._services.on_error = None
        self._services.host = None
        if self._staged is not None:
            self._staged.settled = True
            self._staged = None
        self.placements.retain({})
        self.presentation.apply_updates((RevealsConsumed(tuple(self.presentation.pending_reveals.values())),))
        try:
            self.subscriptions.close()
        except ExceptionGroup as error:
            self._lifecycle.failures.errors.append(error)
        for component in self._claimed:
            component._detach(self)
        self._claimed.clear()
        self.preparation.close()
        self._cache.clear()
        self.queries.publish(())
        self.presentation.retained_composition = None
        self._lifecycle.failures.raise_group()
