"""Own reusable trees, render snapshots, invalidation causes, and their component-path index.

The component runtime owns one cache for its lifetime. Expansion borrows its mutable
collections for one synchronous render, after which snapshots of placements outside the
rendered tree are pruned. Delivery then reindexes the placements, retaining invalidations
raised by mount and unmount hooks.
"""

from collections.abc import Iterable, Mapping

from squid_reactivity.resources import AsyncBinding, PendingMode
from squid_reactivity.topics import DependencyAddress
from squid_ui.paths import ComponentPath
from squid_ui.runtime.async_bindings import async_render_policy
from squid_ui.runtime.definition import AnyComponent
from squid_ui.runtime.instances import ChildInstances
from squid_ui.runtime.tree import ComponentTree, IncrementalRender, _ComponentRender, _ExpandedSubtree
from squid_ui.target_types import RenderTarget


class RenderCache[RenderTargetT: RenderTarget]:
    """Retain reusable tree work until reconciliation removes it or the owner finishes.

    Reuse happens at two levels. Whole trees: the committed tree, and the latest complete
    render with the runtime revision it was rendered at, which can be returned without
    expanding anything. Component snapshots: individual renders and expanded subtrees,
    which expansion reuses when only part of the tree changed.
    """

    def __init__(self) -> None:
        self._committed: ComponentTree[RenderTargetT] | None = None
        self._latest: ComponentTree[RenderTargetT] | None = None
        self._latest_revision = -1
        self._renders: dict[tuple[AnyComponent, ComponentPath], _ComponentRender[RenderTargetT]] = {}
        self._subtrees: dict[ComponentPath, _ExpandedSubtree[RenderTargetT]] = {}
        self._dirty: set[AnyComponent] = set()
        self._forced: set[AnyComponent] = set()
        self._dirty_paths: set[ComponentPath] = set()
        self._paths: dict[AnyComponent, set[ComponentPath]] = {}
        self._force_all = True
        self._uncommitted = False
        self.instances = ChildInstances()

    @property
    def committed(self) -> ComponentTree[RenderTargetT] | None:
        """The tree the runtime last committed."""
        return self._committed

    def adopt(self, tree: ComponentTree[RenderTargetT], *, topology_changed: bool) -> None:
        """Index the delivered placements, preserving hook invalidations."""
        self._committed = tree
        self._uncommitted = False
        if topology_changed:
            self._paths = {}
            for path, component in tree.components.items():
                self._paths.setdefault(component, set()).add(path)
            # Hooks can invalidate a shared instance while the old placement index is still active.
            self.invalidate(tuple(self._dirty), force_all=False, check_dependencies=True)

    def remember(self, tree: ComponentTree[RenderTargetT], revision: int) -> None:
        """Offer a complete tree for reuse until the runtime revision moves past ``revision``."""
        self._latest = tree
        self._latest_revision = revision

    def tree_observations(self) -> set[DependencyAddress]:
        """The addresses read by the committed tree and the latest reusable tree."""
        return {
            address for tree in (self._committed, self._latest) if tree is not None for address in tree.observations
        }

    def reusable_tree(self, revision: int, *, dirty: bool) -> ComponentTree[RenderTargetT] | None:
        """Return a tree that still describes the inputs at ``revision``, without rendering.

        That is the latest complete render at this revision, or else the committed tree when
        nothing is dirty or every attributed change settled back to its committed value.
        """
        if self._latest is not None and self._latest_revision == revision:
            return self._latest
        if self._committed is None:
            return None
        if dirty and not self.can_backdate():
            return None
        if dirty:
            self.rendered()
            self.remember(self._committed, revision)
        return self._committed

    def rendered_tree(
        self, tree: ComponentTree[RenderTargetT], revision: int, *, prefer_committed: bool
    ) -> ComponentTree[RenderTargetT]:
        """Record a fresh expansion and return the tree to stage for it.

        A suspended render keeps its invalidation causes: it has no replacement snapshot for
        the component that suspended, so a retry must not reuse its old subtree. With
        ``prefer_committed``, an equal render returns the committed tree so callers can
        recognize that nothing changed.
        """
        self._prune(tree)
        if tree.suspended:
            self._latest = None
            return tree
        if prefer_committed and self._committed is not None and tree == self._committed:
            tree = self._committed
        self._uncommitted = tree is not self._committed
        self.rendered()
        if not tree.deferred:
            self.remember(tree, revision)
        return tree

    def expansion(self) -> IncrementalRender[RenderTargetT]:
        """Lend the expansion algorithm a view valid for one synchronous render.

        Expansion may replace snapshots and consume dirty entries during a splice.
        It must not retain this view across lifecycle reconciliation, which can replace
        the backing dictionaries. Failed renders do not clear invalidation causes.
        """
        self._uncommitted = True
        if self._force_all:
            # Discard stale snapshots once. If discovery suspends, the completed work
            # from this pass can be reused while the unfinished component retries.
            self._renders.clear()
            self._subtrees.clear()
            self._force_all = False
        return IncrementalRender(
            render_cache=self._renders,
            dirty=self._dirty,
            forced=self._forced,
            force_all=self._force_all,
            subtree_cache=self._subtrees,
            dirty_paths=self._dirty_paths,
            component_paths=self._paths,
            instances=self.instances,
        )

    def observing(self, addresses: set[DependencyAddress]) -> tuple[set[AnyComponent], bool]:
        """Find affected snapshots and whether they account for every address."""
        matched: set[AnyComponent] = set()
        covered: set[DependencyAddress] = set()
        for (component, _path), snapshot in self._renders.items():
            observed = addresses.intersection(snapshot.observation.addresses())
            if observed:
                matched.add(component)
                covered.update(observed)
        return matched, covered == addresses

    def invalidate(
        self,
        components: Iterable[AnyComponent],
        *,
        force_all: bool,
        check_dependencies: bool,
    ) -> None:
        """Attribute invalidations to snapshots and every enclosing subtree.

        Unknown component paths require a full expansion. Explicit invalidations force
        rendering even if observed dependencies still match; dependency invalidations
        may instead be satisfied by the cached observation. The latest tree is no longer
        offered, so its reads stop counting as observed.
        """
        self._latest = None
        if force_all:
            self._force_all = True
        for component in components:
            self._dirty.add(component)
            if not check_dependencies:
                self._forced.add(component)
            paths = self._paths.get(component)
            if not paths:
                self._force_all = True
            else:
                for path in paths:
                    self._dirty_paths.add(path)
                    self._dirty_paths.update(path.ancestors())

    def require_full_render(self) -> None:
        """Ignore reuse when the host explicitly samples nonreactive inputs."""
        self._latest = None
        self._force_all = True

    def can_backdate(self) -> bool:
        """Whether every attributed change settled back to its cached observation."""
        # Expansion overwrites snapshots before delivery. Matching a speculative
        # snapshot says nothing about whether the delivered tree is current.
        if self._uncommitted or self._force_all or self._forced or not self._dirty:
            return False
        for component in self._dirty:
            paths = self._paths.get(component)
            if not paths:
                return False
            for path in paths:
                cached = self._renders.get((component, path))
                if (
                    cached is None
                    or cached.revision != component._state_revision
                    or not cached.observation.current()
                    or cached.observation.addresses() != cached.addresses
                ):
                    return False
        return True

    def pending_atomic_resources(self) -> tuple[AsyncBinding[object], ...]:
        """Return atomic bindings that can settle before the next component-tree render.

        This is deliberately narrower than general cache reuse. Every directly moved render
        source must be an atomic binding from that same snapshot, and no dirty ancestor may
        remove or recontextualize the component before it renders again.
        """
        if self._committed is None or self._force_all or not self._dirty:
            return ()

        # Shared placements may observe different contexts. Let normal expansion settle them.
        if any(len(paths) > 1 for paths in self._paths.values()):
            return ()
        dirty_paths = {
            component: next(iter(paths)) for component in self._dirty if (paths := self._paths.get(component))
        }
        if len(dirty_paths) != len(self._dirty):
            return ()

        found: list[AsyncBinding[object]] = []
        seen: set[int] = set()
        selected = set(dirty_paths.values())
        for component, path in dirty_paths.items():
            if component in self._forced or not selected.isdisjoint(path.ancestors()):
                continue
            cached = self._renders.get((component, path))
            if cached is None or cached.revision != component._state_revision:
                continue
            atomic = {
                id(binding): binding
                for binding in cached.async_bindings
                if async_render_policy(binding).pending_mode is PendingMode.ATOMIC
            }
            moved = cached.observation.changed()
            if not moved or any(id(source) not in atomic for source in moved):
                continue
            bindings = tuple(atomic[id(source)] for source in moved)
            if not all(binding.pending for binding in bindings):
                continue
            for binding in bindings:
                identity = id(binding)
                if identity not in seen:
                    seen.add(identity)
                    found.append(binding)
        return tuple(found)

    def rendered(self) -> None:
        """Clear the causes consumed by a completed expansion or a backdated render."""
        self._dirty.clear()
        self._forced.clear()
        self._force_all = False
        self._dirty_paths.clear()

    def _prune(self, tree: ComponentTree[RenderTargetT]) -> None:
        """Drop snapshots left by placements that this render abandoned.

        A child rendered before its sibling failed or suspended is absent from the tree,
        so nothing subscribes to what it read. A later render must not reuse it. The
        committed tree stays subscribed, so placements a suspended render never reached
        remain reusable unless a speculative render gave them other reads.
        """
        components = tree.components
        if not tree.suspended and len(self._renders) == len(self._subtrees) == len(components):
            return
        committed: Mapping[ComponentPath, AnyComponent] = {}
        subscribed: set[DependencyAddress] = set()
        if tree.suspended and self._committed is not None:
            committed = self._committed.components
            subscribed.update(self._committed.observations)
        self._renders = {
            (component, path): snapshot
            for (component, path), snapshot in self._renders.items()
            if components.get(path) is component
            or (committed.get(path) is component and subscribed.issuperset(snapshot.addresses))
        }
        self._subtrees = {
            path: subtree
            for path, subtree in self._subtrees.items()
            if components.get(path) is subtree.component
            or (committed.get(path) is subtree.component and subscribed.issuperset(subtree.observations))
        }

    def clear(self) -> None:
        """Release every tree, snapshot, and path when the component runtime finishes."""
        self._committed = None
        self._reset_snapshots()

    def abandon(self) -> None:
        """Drop speculative reads when their subscriptions are released.

        Expansion updates snapshots in place, so a failed or discarded render
        can leave even a cached ancestor observing an unsubscribed model.
        The delivered tree stays available for inspection and settlement.
        """
        if self._uncommitted:
            self.instances.revert()
            self._reset_snapshots()

    def _reset_snapshots(self) -> None:
        self.require_full_render()
        self._uncommitted = False
        self._renders.clear()
        self._subtrees.clear()
        self._dirty.clear()
        self._forced.clear()
        self._dirty_paths.clear()
        self._paths.clear()
