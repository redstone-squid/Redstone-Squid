"""Rendered tree values and the reuse state retained by ComponentRuntime.

Expansion updates the supplied cache collections in place. The runtime owns their
lifetime and reconciles candidate trees only after successful delivery.
"""

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Any, Generic, Self

from squid_reactivity import Dependencies
from squid_reactivity.resources import AsyncBinding, PendingMode
from squid_reactivity.topics import DependencyAddress
from squid_ui.authoring.semantic import ComponentPlacement, LayoutNode
from squid_ui.authoring.traversal import map_layout_children
from squid_ui.content.assets import Asset
from squid_ui.context_keys import ContextKey
from squid_ui.paths import ROOT, ComponentPath, Key
from squid_ui.runtime.async_bindings import async_render_policy
from squid_ui.runtime.definition import AnyComponent, ContextT, RenderTargetT
from squid_ui.runtime.instances import ChildInstances
from squid_ui.scene.model import QueryIndexOwner
from squid_ui.target_types import RenderTarget


@dataclass(frozen=True, slots=True)
class ComponentTree(QueryIndexOwner, Generic[RenderTargetT, ContextT]):  # noqa: UP046 - imported TypeVars preserve contravariance
    """Layout nodes from a render, with the components that produced them.

    Child boundaries have been expanded into layout nodes; these nodes still need
    target planning before delivery. The component paths let ComponentRuntime
    determine which instances entered or left the delivered tree.
    """

    nodes: tuple[LayoutNode[RenderTargetT, ContextT], ...]
    components: Mapping[ComponentPath, AnyComponent]
    assets: tuple[Asset, ...] = ()
    document_key: Key | None = None
    deferred: tuple[AnyComponent, ...] = ()
    """Children deferred for loading. A tree with deferred children is incomplete: do not plan, draw, or commit it."""
    async_bindings: tuple[AsyncBinding[object], ...] = ()
    """Async resources observed during rendering, including an atomic resource that suspended expansion."""
    observations: tuple[DependencyAddress, ...] = ()
    """The bus addresses of every shared cell this render read, deduplicated.

    A frontend reconciles its subscriptions against this so a panel follows exactly what it
    currently looks at. Over-subscribing is the safe direction: a staged render that is later
    discarded costs at most one spurious refresh, while a missed subscription is a stale panel
    until someone clicks it.
    """
    _topology: object = field(default_factory=object, compare=False, repr=False)
    suspended: bool = False
    """An atomic resource interrupted expansion; load it and render again before planning."""

    authored_nodes: Mapping[ComponentPath, tuple[LayoutNode[RenderTargetT, ContextT], ...]] = field(
        default_factory=dict, compare=False, repr=False
    )
    """Original nodes by component placement, retaining boundaries and local keys for inspection."""

    deferred_paths: Mapping[ComponentPath, AnyComponent] = field(default_factory=dict, compare=False, repr=False)
    query_nodes: Mapping[ComponentPath, tuple[LayoutNode[RenderTargetT, ContextT], ...]] | None = field(
        default=None, compare=False, repr=False
    )

    def __post_init__(self) -> None:
        # Render topology is fixed even when its components' reactive state changes.
        if self.query_nodes is not None:
            object.__setattr__(self, "query_nodes", MappingProxyType(dict(self.query_nodes)))
        object.__setattr__(self, "deferred_paths", MappingProxyType(dict(self.deferred_paths)))
        object.__setattr__(self, "components", MappingProxyType(dict(self.components)))
        object.__setattr__(self, "authored_nodes", MappingProxyType(dict(self.authored_nodes)))

    def with_query_nodes(self, roots: tuple[LayoutNode[RenderTargetT, ContextT], ...]) -> Self:
        """Index the expanded placements, including visible Suspense fallbacks."""
        nodes = {ROOT: roots}

        def collect(
            node: LayoutNode[RenderTargetT, ContextT], path: str
        ) -> tuple[LayoutNode[RenderTargetT, ContextT], ...]:
            if isinstance(node, ComponentPlacement) and node.placement not in nodes:
                children = node.children
                while (
                    len(children) == 1
                    and isinstance(children[0], ComponentPlacement)
                    and children[0].placement == node.placement
                ):
                    children = children[0].children
                nodes[node.placement] = children
            return (map_layout_children(node, path, collect),)

        for i, node in enumerate(roots):
            collect(node, str(i))
        return replace(self, query_nodes=nodes)

    def pending_bindings(self, mode: PendingMode) -> tuple[AsyncBinding[object], ...]:
        """Return the observed async bindings still pending that present ``mode`` while pending."""
        return tuple(
            binding
            for binding in self.async_bindings
            if async_render_policy(binding).pending_mode is mode and binding.pending
        )


@dataclass(slots=True)
class _ComponentRender[RenderTargetT: RenderTarget, ContextT = object]:
    """One component's current pure render result and everything that read produced."""

    needs_expansion: bool
    revision: int
    root: bool
    inherited_context: dict[ContextKey[Any], object]
    child_context: dict[ContextKey[Any], object]
    nodes: tuple[LayoutNode[RenderTargetT, ContextT], ...]
    assets: tuple[Asset, ...]
    document_key: Key | None
    observation: Dependencies
    addresses: tuple[DependencyAddress, ...]
    async_bindings: tuple[AsyncBinding[object], ...]


@dataclass(slots=True)
class _ExpandedSubtree[RenderTargetT: RenderTarget, ContextT = object]:
    """A complete expansion below one stable component path."""

    component: AnyComponent
    inherited_context: dict[ContextKey[Any], object]
    nodes: tuple[LayoutNode[RenderTargetT, ContextT], ...]
    components: dict[ComponentPath, AnyComponent]
    assets: tuple[Asset, ...]
    async_bindings: tuple[AsyncBinding[object], ...]
    observations: tuple[DependencyAddress, ...]
    topology: object = field(default_factory=object)


@dataclass(slots=True)
class IncrementalRender[RenderTargetT: RenderTarget = RenderTarget, ContextT = object]:
    """Keep reusable renders and track which components need another render.

    render_cache stores individual component results; subtree_cache stores results
    with their children already expanded. Dirty sets identify which cached results
    need checking or replacement. RenderCache retains these collections across
    renders and lends them to tree expansion for synchronous updates. Standalone callers
    can also construct an independent view.
    """

    render_cache: dict[tuple[AnyComponent, ComponentPath], _ComponentRender[RenderTargetT, ContextT]] = field(
        default_factory=dict
    )
    """Each placement's last render snapshot, keyed by instance and path."""
    dirty: set[AnyComponent] = field(default_factory=set)
    forced: set[AnyComponent] = field(default_factory=set)
    """Dirty components whose dependencies must not be consulted -- re-render regardless."""
    force_all: bool = False
    subtree_cache: dict[ComponentPath, _ExpandedSubtree[RenderTargetT, ContextT]] = field(default_factory=dict)
    dirty_paths: set[ComponentPath] = field(default_factory=set)
    component_paths: dict[AnyComponent, set[ComponentPath]] | None = None
    """Where each component sat last time, for locating a splice. None disables splicing."""

    instances: ChildInstances = field(default_factory=ChildInstances)
    inside: dict[ComponentPath, list[tuple[AnyComponent, ComponentPath]]] | None = None
    """The snapshots at and below each place, listed when an expansion first needs them."""

    def force(self, component: AnyComponent, path: ComponentPath) -> None:
        """Render this placement again, with every enclosing subtree."""
        self.dirty.add(component)
        self.forced.add(component)
        self.dirty_paths.add(path)
        self.dirty_paths.update(path.ancestors())

    def force_inside(self, path: ComponentPath) -> None:
        """Render a component again with everything in it, which may have read its arguments."""
        if self.inside is None:
            self.inside = defaultdict(list)
            for placed in self.render_cache:
                for place in (placed[1], *placed[1].ancestors()):
                    self.inside[place].append(placed)
        for component, place in self.inside.get(path, ()):
            self.force(component, place)
