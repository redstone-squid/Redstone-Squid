"""Expand components and splice dirty subtrees using caller-owned render caches.

Each expansion collects layout, assets, dependencies, and deferred children. It
produces a candidate tree without running mount or unmount lifecycle hooks.
"""

from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import replace
from functools import partial
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, cast

from squid_reactivity import capture_reads
from squid_reactivity.resources import (
    AsyncBinding,
    AtomicResourcePending,
    Failed,
    Ready,
    observe_async_bindings,
)
from squid_reactivity.topics import DependencyAddress
from squid_reactivity.transactions import read_only
from squid_ui import chrome, nav
from squid_ui._context import render_context
from squid_ui.authoring.semantic import (
    Boundary,
    ComponentPlacement,
    Contextual,
    Document,
    DocumentLike,
    Group,
    LayoutNode,
)
from squid_ui.authoring.traversal import map_layout_children
from squid_ui.content.assets import Asset
from squid_ui.content.text import NEUTRAL, Localization, current_localization, localization_scope
from squid_ui.context_keys import ContextKey
from squid_ui.errors import LayoutInvariantError
from squid_ui.paths import ROOT, ComponentPath, Key, Position, encode
from squid_ui.runtime.definition import AnyComponent, Component, Description, RuntimeOwner, StatelessComponent
from squid_ui.runtime.error_boundary import ErrorBoundary
from squid_ui.runtime.loading import load_until_renderable
from squid_ui.runtime.preparation import ComponentPreparation, needs_load
from squid_ui.runtime.suspense import Suspense
from squid_ui.runtime.tree import (
    ComponentTree,
    IncrementalRender,
    _ComponentRender,
    _ExpandedSubtree,
)
from squid_ui.target_types import RenderTarget

if TYPE_CHECKING:
    from squid_ui.planning.request import StaticPlanOptions


def _document[RenderTargetT: RenderTarget, ContextT = object](
    rendered: DocumentLike[RenderTargetT, ContextT], path: ComponentPath
) -> Document[RenderTargetT, ContextT]:
    """Normalize whatever `render()` returned, allowing a document key only at the root."""
    document = Document.of(rendered)
    if document.key is not None and path != ROOT:
        message = f"{path}: only the root component may return a keyed Document"
        raise LayoutInvariantError(message)
    return document


class _InlineRender[RenderTargetT: RenderTarget, ContextT]:
    """Resolve inline layout while the enclosing component still captures reads."""

    def __init__(self) -> None:
        self.active: set[int] = set()
        self.assets: list[Asset] = []
        self.needs_expansion = False
        self.described = Counter[str]()

    def expand(self, node: LayoutNode[RenderTargetT, ContextT], path: str) -> list[LayoutNode[RenderTargetT, ContextT]]:
        if isinstance(node, Description):
            self.needs_expansion = True
            kind = node.component.__name__
            self.described[kind] += 1
            return [Boundary(cast(Component[RenderTargetT, ContextT], node), Position(kind, self.described[kind] - 1))]
        if isinstance(node, Component | Boundary | Contextual):
            self.needs_expansion = True
            return [node]
        if not isinstance(node, StatelessComponent):
            return [map_layout_children(node, path, self.expand)]
        if id(node) in self.active:
            message = f"{path}: stateless component embedding cycle"
            raise LayoutInvariantError(message)
        self.active.add(id(node))
        try:
            document = Document.of(node.render())
            if document.key is not None:
                message = f"{path}: only the root component may return a keyed Document"
                raise LayoutInvariantError(message)
            self.assets.extend(document.assets)
            return self.children(document, path)
        finally:
            self.active.remove(id(node))

    def children(
        self, document: Document[RenderTargetT, ContextT], path: str
    ) -> list[LayoutNode[RenderTargetT, ContextT]]:
        return [
            result for index, child in enumerate(document.children) for result in self.expand(child, f"{path}.{index}")
        ]


def render_static_document[RenderTargetT: RenderTarget, ContextT](
    content: DocumentLike[RenderTargetT, ContextT], options: StaticPlanOptions
) -> Document[RenderTargetT, ContextT]:
    """Render once with the planner's labels, language and navigation, without mounting."""
    localization = options.get("localization", NEUTRAL)
    navigation = options.get("nav")
    context: dict[ContextKey[Any], object] = {
        chrome.current: options.get("chrome", chrome.default),
        chrome.localization: localization,
        nav.factory: nav.auto if navigation is None else navigation,
    }
    plugins = None
    if isinstance(content, Component):
        content._seal_ownership()
        plugins = content._plugins
    with (
        localization_scope(localization),
        render_context(context, plugins) as frame,
        read_only(),
    ):
        own = Document.of(content.render() if isinstance(content, Component) else content)
        frame.writable = False
        inline = _InlineRender[RenderTargetT, ContextT]()
        nodes = inline.children(own, str(ROOT))
        return Document(tuple(nodes), (*own.assets, *inline.assets), own.key)


class _Caught(Exception):
    """An error boundary caught an error; the expansion stops so the caller can record it."""

    def __init__(self, boundary: ErrorBoundary[Any, Any], path: ComponentPath, error: Exception) -> None:
        super().__init__(boundary, path, error)
        self.boundary = boundary
        self.path = path
        self.error = error


def _same_context(left: dict[ContextKey[Any], object], right: dict[ContextKey[Any], object]) -> bool:
    return left.keys() == right.keys() and all(key.matches(value, right[key]) for key, value in left.items())


class _Marks:
    """How far a render's collections reached before one component expanded."""

    def __init__(self, render: _TreeRender[Any, Any]) -> None:
        self.components = len(render.components)
        self.deferred = len(render.deferred)
        self.assets = len(render.assets)
        self.bindings = len(render.observed_bindings)
        self.observations = len(render.observed_addresses)

    def rollback(self, render: _TreeRender[Any, Any]) -> None:
        """Keep the boundary itself, the first placement appended since the mark."""
        del render.components[self.components + 1 :]
        del render.deferred[self.deferred :]
        del render.assets[self.assets :]
        del render.observed_bindings[self.bindings :]
        del render.observed_addresses[self.observations :]


class _TreeRender[RenderTargetT: RenderTarget, ContextT = object]:
    """Expand one tree while collecting components, assets, dependencies, and async bindings.

    Instances are single-use. The supplied IncrementalRender owns caches that survive
    this expansion and allow unchanged subtrees to be reused.
    """

    def __init__(
        self,
        root: Component[RenderTargetT, ContextT],
        *,
        runtime: RuntimeOwner | None,
        context: dict[ContextKey[Any], object],
        defer: Callable[[Component[RenderTargetT, ContextT]], bool] | None,
        incremental: IncrementalRender[RenderTargetT, ContextT],
    ) -> None:
        self.root = root
        self.runtime = runtime
        self.context = context
        self.defer = defer
        self.incremental = incremental
        # How many unsettled Suspense components enclose the current expansion. Below one, a
        # child that still needs on_load is deferred whatever `defer` says.
        self.suspending = 0
        # Depth-first expansion keeps each subtree contiguous, even on a cache hit.
        self.components: list[tuple[ComponentPath, AnyComponent]] = []
        self.assets: list[Asset] = []
        self.document_key: Key | None = None
        self.active: set[int] = set()
        self.deferred: list[tuple[ComponentPath, AnyComponent]] = []
        self.observed_addresses: list[DependencyAddress] = []
        self.observed_bindings: list[AsyncBinding[object]] = []

    def run(self) -> ComponentTree[RenderTargetT, ContextT]:
        """Expand the tree, splicing in place when only part of it changed."""
        incremental = self.incremental
        incremental.inside = None
        spliced: _ExpandedSubtree[RenderTargetT, ContextT] | None = None
        attempted_splices: set[AnyComponent] = set()
        try:
            try:
                spliced = _splice_dirty_subtrees(self.root, self.context, incremental, self.expand, attempted_splices)
            except AtomicResourcePending:
                # Earlier siblings may already have replaced their cached subtrees.
                incremental.subtree_cache.pop(ROOT, None)
                raise
            except Exception:
                # Only a full expansion passes through every error boundary above the failure.
                spliced = None
            if spliced is None:
                # Keep the attempt's renders but discard its partial state. Their ancestors'
                # cached subtrees still describe the old content, so if this expansion is
                # interrupted too, the next one must not splice into them.
                incremental.dirty.difference_update(attempted_splices)
                incremental.forced.difference_update(attempted_splices)
                incremental.subtree_cache.pop(ROOT, None)
                self._reset()
                nodes = tuple(self.expand(self.root, ROOT, self.context))
            else:
                return self._spliced_tree(spliced)
        except AtomicResourcePending as pending:
            # Keep reads from completed subtrees while the frontend settles the resource.
            self.observed_bindings.append(pending.resource)
            return ComponentTree(
                (),
                dict(self.components),
                async_bindings=tuple(dict.fromkeys(self.observed_bindings)),
                observations=tuple(dict.fromkeys(self.observed_addresses)),
                suspended=True,
            )
        # A deferred render has no complete root expansion, so there is no topology to carry.
        root_subtree = None if self.deferred else incremental.subtree_cache.get(ROOT)
        return ComponentTree(
            nodes,
            root_subtree.components if root_subtree is not None else dict(self.components),
            tuple(self.assets),
            self.document_key,
            tuple(dict.fromkeys(child for _, child in self.deferred)),
            tuple(dict.fromkeys(self.observed_bindings)),
            tuple(dict.fromkeys(self.observed_addresses)),
            root_subtree.topology if root_subtree is not None else object(),
            deferred_paths=dict(self.deferred),
        )

    def _reset(self) -> None:
        """Drop everything a failed splice attempt accumulated, in place."""
        self.incremental.inside = None
        self.components.clear()
        self.assets.clear()
        self.active.clear()
        self.deferred.clear()
        self.observed_addresses.clear()
        self.observed_bindings.clear()
        self.document_key = None

    def _spliced_tree(
        self, subtree: _ExpandedSubtree[RenderTargetT, ContextT]
    ) -> ComponentTree[RenderTargetT, ContextT]:
        """Publish the complete root expansion after splicing."""
        if self.runtime is not None:
            for held in subtree.components.values():
                self.runtime.claim(held)
        return ComponentTree(
            subtree.nodes,
            subtree.components,
            subtree.assets,
            self.incremental.render_cache[(self.root, ROOT)].document_key,
            (),
            subtree.async_bindings,
            subtree.observations,
            subtree.topology,
        )

    def rendered(
        self,
        component: Component[RenderTargetT, ContextT],
        path: ComponentPath,
        inherited_context: dict[ContextKey[Any], object],
    ) -> _ComponentRender[RenderTargetT, ContextT]:
        """This component's render snapshot, reused when nothing it read has moved."""
        component._seal_ownership()
        incremental = self.incremental
        render_cache = incremental.render_cache
        cached = render_cache.get((component, path))
        revision = component._state_revision
        dependency_check = component in incremental.dirty and component not in incremental.forced
        if (
            cached is not None
            and not incremental.force_all
            and component not in incremental.forced
            and cached.revision == revision
            and cached.root == (path == ROOT)
            and _same_context(cached.inherited_context, inherited_context)
            and (component not in incremental.dirty or (dependency_check and cached.observation.current()))
        ):
            current_addresses = cached.observation.addresses()
            cached.addresses = current_addresses
            self.observed_addresses.extend(current_addresses)
            self.observed_bindings.extend(cached.async_bindings)
            self.assets.extend(cached.assets)
            return cached

        # If this render raises, a fallback may still complete the tree. Leave no old result
        # behind that a later expansion could mistake for this one.
        render_cache.pop((component, path), None)
        local_context = dict(inherited_context)
        with (
            render_context(local_context, component._plugins) as frame,
            read_only(),
            capture_reads() as observation,
            observe_async_bindings() as bindings,
        ):
            own = _document(component.render(), path)
            frame.writable = False
            inline = _InlineRender[RenderTargetT, ContextT]()
            nodes = tuple(inline.children(own, str(path)))
        snapshot = _ComponentRender[RenderTargetT, ContextT](
            inline.needs_expansion,
            revision,
            path == ROOT,
            dict(inherited_context),
            local_context,
            nodes,
            (*own.assets, *inline.assets),
            own.key,
            observation,
            observation.addresses(),
            tuple(dict.fromkeys(bindings)),
        )
        self.observed_addresses.extend(snapshot.addresses)
        self.observed_bindings.extend(snapshot.async_bindings)
        self.assets.extend(snapshot.assets)
        render_cache[(component, path)] = snapshot
        # State can move again before delivery. Invalidate speculative placements too.
        if incremental.component_paths is not None:
            incremental.component_paths.setdefault(component, set()).add(path)
        return snapshot

    def _reuse_subtree(
        self,
        path: ComponentPath,
        component: Component[RenderTargetT, ContextT],
        inherited_context: dict[ContextKey[Any], object],
    ) -> _ExpandedSubtree[RenderTargetT, ContextT] | None:
        """The cached expansion at this path, if it still describes this component here."""
        incremental = self.incremental
        cached = incremental.subtree_cache.get(path)
        if (
            incremental.force_all
            or path in incremental.dirty_paths
            or cached is None
            or cached.component is not component
            or not _same_context(cached.inherited_context, inherited_context)
        ):
            return None
        return cached

    def expand(
        self,
        component: Component[RenderTargetT, ContextT],
        path: ComponentPath,
        inherited_context: dict[ContextKey[Any], object],
    ) -> list[LayoutNode[RenderTargetT, ContextT]]:
        """Render this component and splice its children in."""
        identity = id(component)
        if identity in self.active:
            message = f"{path}: component embedding cycle"
            raise LayoutInvariantError(message)
        cached_subtree = self._reuse_subtree(path, component, inherited_context)
        if cached_subtree is not None:
            return self._adopt(cached_subtree)

        marks = _Marks(self)
        self.components.append((path, component))
        if self.runtime is not None:
            self.runtime.claim(component)
        self.active.add(identity)
        embed_keys: set[str] = set()
        snapshot = self.rendered(component, path, inherited_context)
        context = snapshot.child_context
        # A boundary that rendered its fallback no longer catches: fallback errors go further up.
        catcher = component if isinstance(component, ErrorBoundary) and component.error is None else None
        suspense = (
            component if isinstance(component, Suspense) and not isinstance(component.loaded.status, Ready) else None
        )

        def expand_item(
            item: LayoutNode[RenderTargetT, ContextT], item_path: str
        ) -> list[LayoutNode[RenderTargetT, ContextT]]:
            if isinstance(item, Contextual):
                prepared: list[Group[RenderTargetT, ContextT]] = []
                for index, slot in enumerate(item.components):
                    expanded = expand_item(slot, f"{item_path}.slots.{index}")
                    prepared.append(Group(tuple(expanded), key=slot.key))
                return [replace(item, _prepared=tuple(prepared), _scope=path)]
            if isinstance(item, Component):
                item = Boundary(item, item._composition_key)
            if isinstance(item, Boundary):
                # Saved state names a placement by its path as text.
                if (name := encode(item.key)) in embed_keys:
                    message = f"{item_path}: duplicate Boundary key {item.key!r}"
                    raise LayoutInvariantError(message)
                embed_keys.add(name)
                child_path = path.child(item.key)
                child_component = item.component
                if isinstance(child_component, Description):
                    child_component = self.incremental.instances.resolve(child_path, child_component, self.incremental)
                if not isinstance(child_component, Component):
                    message = f"{item_path}: Boundary does not contain a Component"
                    raise LayoutInvariantError(message)
                # Before the defer check: a deferred child still reaches the mount through
                # its parent when its on_load writes state.
                child_component._parent = component
                if self.runtime is not None:
                    self.runtime.claim(child_component)
                if (self.defer is not None and self.defer(child_component)) or (
                    self.suspending and needs_load(child_component)
                ):
                    self.deferred.append((child_path, child_component))
                    return []
                expanded = tuple(self.expand(child_component, child_path, context))
                return [ComponentPlacement(expanded, key=item.key, placement=child_path)]
            return [map_layout_children(item, item_path, expand_item)]

        def expand_nodes(
            items: Sequence[LayoutNode[RenderTargetT, ContextT]],
        ) -> list[LayoutNode[RenderTargetT, ContextT]]:
            nodes: list[LayoutNode[RenderTargetT, ContextT]] = []
            for index, item in enumerate(items):
                nodes.extend(expand_item(item, f"{path}.{index}"))
            return nodes

        def suspend(suspense: Suspense[RenderTargetT, ContextT]) -> list[LayoutNode[RenderTargetT, ContextT]]:
            """Drop the unfinished child and show the fallback until the child's loads settle."""
            marks.rollback(self)
            embed_keys.clear()
            if isinstance(status := suspense.loaded.status, Failed):
                raise status.error
            suspense._settle = partial(_settle_loads, suspense.child, dict(context))
            self.observed_bindings.append(suspense.loaded)
            self.observed_addresses.append(suspense.loaded.address)
            fallback = _document(suspense.fallback, path)
            self.assets.extend(fallback.assets)
            with (
                render_context(context) as frame,
                read_only(),
                capture_reads() as reads,
                observe_async_bindings() as bindings,
            ):
                frame.writable = False
                inline = _InlineRender[RenderTargetT, ContextT]()
                children = inline.children(fallback, str(path))
            snapshot.observation.sources.update(reads.sources)
            self.observed_addresses.extend(reads.addresses())
            self.observed_bindings.extend(bindings)
            self.assets.extend(inline.assets)
            return expand_nodes(children)

        try:
            try:
                self.suspending += suspense is not None
                nodes = expand_nodes(snapshot.nodes) if snapshot.needs_expansion else list(snapshot.nodes)
                waiting = len(self.deferred) > marks.deferred
            except AtomicResourcePending:
                if suspense is None:
                    raise
                nodes, waiting = [], True
            finally:
                self.suspending -= suspense is not None
            if suspense is not None and waiting:
                nodes = suspend(suspense)
            if snapshot.document_key is not None:
                self.document_key = snapshot.document_key
            if len(self.deferred) == marks.deferred:
                self.incremental.subtree_cache[path] = _ExpandedSubtree[RenderTargetT, ContextT](
                    component,
                    dict(inherited_context),
                    tuple(nodes),
                    dict(self.components[marks.components :]),
                    tuple(self.assets[marks.assets :]),
                    tuple(dict.fromkeys(self.observed_bindings[marks.bindings :])),
                    tuple(dict.fromkeys(self.observed_addresses[marks.observations :])),
                )
            else:
                # An incomplete expansion must never be reused: the deferred child is missing.
                self.incremental.subtree_cache.pop(path, None)
        except AtomicResourcePending, _Caught:
            raise
        except Exception as error:
            if catcher is None:
                raise
            raise _Caught(catcher, path, error) from error
        else:
            return nodes
        finally:
            self.active.remove(identity)

    def _adopt(self, cached: _ExpandedSubtree[RenderTargetT, ContextT]) -> list[LayoutNode[RenderTargetT, ContextT]]:
        """Take a reused subtree's components and observations into this render."""
        for cached_path, cached_component in cached.components.items():
            cached_identity = id(cached_component)
            if cached_identity in self.active:
                message = f"{cached_path}: component embedding cycle"
                raise LayoutInvariantError(message)
            self.components.append((cached_path, cached_component))
            if self.runtime is not None:
                self.runtime.claim(cached_component)
        self.assets.extend(cached.assets)
        self.observed_bindings.extend(cached.async_bindings)
        self.observed_addresses.extend(cached.observations)
        return list(cached.nodes)


def render_component_tree[RenderTargetT: RenderTarget, ContextT = object](
    root: Component[RenderTargetT, ContextT],
    *,
    runtime: RuntimeOwner | None = None,
    context: dict[ContextKey[Any], object] | None = None,
    defer: Callable[[Component[RenderTargetT, ContextT]], bool] | None = None,
    incremental: IncrementalRender[RenderTargetT, ContextT] | None = None,
) -> ComponentTree[RenderTargetT, ContextT]:
    """Render and expand a component tree, preserving keyed component identity.

    ``defer`` makes this a *discovery* render: an embedded component it selects is recorded in
    :attr:`ComponentTree.deferred` and not expanded, so its :meth:`Component.render` is not
    called. That is what lets a frontend run :meth:`Component.on_load` before a component
    renders for the first time. The resulting tree is incomplete by construction; see
    :attr:`ComponentTree.deferred`.

    ``incremental`` is the caller's reuse state, updated in place. Omitting it renders cold.

    When an :class:`ErrorBoundary` catches an error, the boundary records it and the tree
    renders again with its fallback.
    """
    incremental = incremental if incremental is not None else IncrementalRender()
    if context is None or chrome.localization not in context:
        context = {**(context or {}), chrome.localization: current_localization()}
    with localization_scope(cast(Localization, context[chrome.localization])):
        while True:
            try:
                tree = _TreeRender(
                    root,
                    runtime=runtime,
                    context=context,
                    defer=defer,
                    incremental=incremental,
                ).run()
                break
            except _Caught as caught:
                # Each boundary catches at most once, since it stops catching once it shows its fallback.
                caught.boundary.catch(caught.error)
                incremental.force(caught.boundary, caught.path)
    if runtime is not None and not tree.deferred and not tree.suspended:
        runtime.placements.select(tree.components)
    return replace(
        tree,
        authored_nodes=MappingProxyType(
            {
                path: rendered.nodes
                for path, component in tree.components.items()
                if (rendered := incremental.render_cache.get((component, path))) is not None
            }
        ),
    )


async def _settle_loads(root: AnyComponent, context: dict[ContextKey[Any], object]) -> None:
    """Load a Suspense child detached from any runtime: its components stay unclaimed."""
    await load_until_renderable(
        root, partial(render_component_tree, root, context=context, defer=needs_load), ComponentPreparation()
    )


def _splice_dirty_subtrees[RenderTargetT: RenderTarget, ContextT = object](
    root: Component[RenderTargetT, ContextT],
    context: dict[ContextKey[Any], object],
    incremental: IncrementalRender[RenderTargetT, ContextT],
    expand: Callable[
        [Component[RenderTargetT, ContextT], ComponentPath, dict[ContextKey[Any], object]],
        list[LayoutNode[RenderTargetT, ContextT]],
    ],
    attempted: set[AnyComponent],
) -> _ExpandedSubtree[RenderTargetT, ContextT] | None:
    """Replace dirty cached subtrees without rerendering unaffected ancestors.

    Splicing requires unchanged assets, async bindings, and bus observations so cached
    parent metadata remains valid. Return None
    when a full expansion is needed; attempted records work already rendered.
    """
    dirty = incremental.dirty
    render_cache = incremental.render_cache
    subtree_cache = incremental.subtree_cache
    if incremental.force_all or not dirty or (root, ROOT) not in render_cache:
        return None
    root_subtree = subtree_cache.get(ROOT)
    if root_subtree is None or not _same_context(root_subtree.inherited_context, context):
        return None
    # Splicing indexes one location per instance. Shared trees still reuse per-placement
    # render and subtree caches, but expand their topology to visit every dirty placement.
    paths_by_component = {held: path for path, held in root_subtree.components.items()}
    if len(paths_by_component) != len(root_subtree.components):
        return None
    selected = {paths_by_component[component]: component for component in dirty if component in paths_by_component}
    if len(selected) != len(dirty) or ROOT in selected:
        return None

    # Expand only the highest dirty ancestor. Remember which renders a fallback can reuse.
    groups: dict[ComponentPath, list[tuple[AnyComponent, ComponentPath]]] = {}
    for path, component in selected.items():
        highest = path
        for ancestor in path.ancestors():
            if ancestor in selected:
                highest = ancestor
        groups.setdefault(highest, []).append((component, path))

    # Capture the old branches before expansion overwrites them. Each parent needs one
    # walk of its authored nodes, even when many siblings changed together.
    branches: dict[ComponentPath, dict[ComponentPath, _ExpandedSubtree[RenderTargetT, ContextT]]] = {}
    for path in groups:
        child_path = path
        for parent_path in path.ancestors():
            children = branches.setdefault(parent_path, {})
            if child_path in children:
                break
            children[child_path] = subtree_cache[child_path]
            child_path = parent_path

    for path in sorted(groups, key=len, reverse=True):
        previous = subtree_cache[path]
        candidate_nodes = tuple(expand(selected[path], path, previous.inherited_context))
        attempted.update(component for component, key in groups[path] if (component, key) in render_cache)
        candidate = subtree_cache.get(path)
        if candidate is None or not _same_subtree_presentation_metadata(previous, candidate):
            return None
        if candidate_nodes != candidate.nodes:
            candidate.nodes = candidate_nodes

    # Children must be complete before their parent is copied into its own parent.
    for path in sorted(branches, key=len, reverse=True):
        parent = subtree_cache[path]
        if (parent.component, path) not in render_cache:
            return None
        replacements = {key: subtree_cache[key].nodes for key in branches[path]}
        spliced = _replace_placements(parent.nodes, replacements)
        if spliced is None:
            return None
        components = parent.components
        for key, old in branches[path].items():
            new = subtree_cache[key]
            if old.components is new.components or _same_component_map(old.components, new.components):
                continue
            if components is parent.components:
                components = dict(components)
            for removed_path in old.components:
                components.pop(removed_path, None)
            components.update(new.components)
        subtree_cache[path] = replace(
            parent,
            nodes=spliced,
            components=components,
            topology=parent.topology if components is parent.components else object(),
        )
    return subtree_cache.get(ROOT)


def _same_component_map(left: dict[ComponentPath, AnyComponent], right: dict[ComponentPath, AnyComponent]) -> bool:
    return left.keys() == right.keys() and all(left[path] is right[path] for path in left)


def _same_subtree_presentation_metadata[RenderTargetT: RenderTarget, ContextT = object](
    left: _ExpandedSubtree[RenderTargetT, ContextT], right: _ExpandedSubtree[RenderTargetT, ContextT]
) -> bool:
    return (
        left.assets == right.assets
        and left.async_bindings == right.async_bindings
        and left.observations == right.observations
    )


def _replace_placements[RenderTargetT: RenderTarget, ContextT = object](
    nodes: tuple[LayoutNode[RenderTargetT, ContextT], ...],
    replacements: dict[ComponentPath, tuple[LayoutNode[RenderTargetT, ContextT], ...]],
) -> tuple[LayoutNode[RenderTargetT, ContextT], ...] | None:
    """Consume replacements at direct child boundaries. A missing placement requires a full render."""

    def visit(node: LayoutNode[RenderTargetT, ContextT], path: str) -> tuple[LayoutNode[RenderTargetT, ContextT]]:
        if isinstance(node, ComponentPlacement):
            children = replacements.pop(node.placement, None)
            if children is None:
                return (node,)
            return (replace(node, children=children),)
        return (map_layout_children(node, path, visit),)

    spliced = tuple(visit(node, f"$.{index}")[0] for index, node in enumerate(nodes))
    return None if replacements else spliced
