"""Mount component instances and track the visibility of their delivered placements."""

from collections.abc import Mapping
from types import MappingProxyType

from squid_ui.errors import FailureCollector
from squid_ui.paths import ComponentPath, sort_key
from squid_ui.runtime.definition import AnyComponent
from squid_ui.runtime.services.lifecycle import ServiceLifecycle


def _placements(components: Mapping[ComponentPath, AnyComponent]) -> dict[AnyComponent, list[ComponentPath]]:
    by_instance: dict[AnyComponent, list[ComponentPath]] = {}
    for path, component in components.items():
        by_instance.setdefault(component, []).append(path)
    return by_instance


class ComponentLifecycle:
    """Match mount/unmount once per instance and show/hide once per placement.

    Register each transition before calling application hooks. If a hook finishes
    the runtime, shutdown sees exactly the mounts and visibility changes already
    started, and the interrupted delivery cannot publish later transitions.
    """

    def __init__(self, services: ServiceLifecycle) -> None:
        self.services = services
        self.closed = False
        self._mounted: dict[ComponentPath, AnyComponent] = {}
        self._visible: dict[ComponentPath, AnyComponent] = {}
        self.components = MappingProxyType(self._mounted)
        self.visible = MappingProxyType(self._visible)
        self.failures = FailureCollector("component lifecycle failed")

    def hide_removed(self, desired: Mapping[ComponentPath, AnyComponent]) -> None:
        removed = ((path, held) for path, held in self._visible.items() if desired.get(path) is not held)
        for path, component in sorted(removed, key=lambda item: (len(item[0]), sort_key(item[0])), reverse=True):
            if self._visible.get(path) is not component:
                continue
            del self._visible[path]
            with self.failures:
                component.on_hide(path)

    def show_added(self, desired: Mapping[ComponentPath, AnyComponent]) -> None:
        added = ((path, held) for path, held in desired.items() if self._visible.get(path) is not held)
        for path, component in sorted(added, key=lambda item: (len(item[0]), sort_key(item[0]))):
            if self.closed:
                return
            if self._visible.get(path) is component:
                continue
            self._visible[path] = component
            with self.failures:
                component.on_show(path)

    def reconcile(self, desired: Mapping[ComponentPath, AnyComponent]) -> None:
        previous = _placements(self._mounted)
        following = _placements(desired)
        removed = [(component, paths) for component, paths in previous.items() if component not in following]
        self._unmount(removed)
        if self.closed:
            return

        # Relocating a retained instance updates its paths without another mount.
        self._mounted.clear()
        self._mounted.update((path, component) for path, component in desired.items() if component in previous)
        added = [(component, paths) for component, paths in following.items() if component not in previous]
        self._mount(added)

    def _mount(self, added: list[tuple[AnyComponent, list[ComponentPath]]]) -> None:
        for component, paths in sorted(added, key=lambda item: min(map(len, item[1]))):
            if self.closed:
                return
            self._mounted.update(dict.fromkeys(paths, component))
            owner = component._owned_services
            try:
                if owner is not None:
                    self.services.activate(owner)
                component.on_mount()
            except Exception as error:
                if owner is not None:
                    self._retire_services(component, paths)
                    self.services.cancel(owner)
                self.failures.errors.append(error)

    def _retire_services(self, component: AnyComponent, paths: list[ComponentPath]) -> None:
        owner = component._owned_services
        if owner is None:
            return
        for path in paths:
            for parent in path.ancestors():
                ancestor = self._mounted.get(parent)
                if ancestor is not None and ancestor._owned_services is not None:
                    self.services.retire_before(owner, ancestor._owned_services)

    def _unmount(self, removed: list[tuple[AnyComponent, list[ComponentPath]]]) -> None:
        # Capture ancestry from the delivered placements before any hook can change them.
        for component, paths in removed:
            self._retire_services(component, paths)
        for component, paths in sorted(removed, key=lambda item: max(map(len, item[1])), reverse=True):
            # A previous hook can finish the runtime and unmount the remaining instances.
            if self._mounted.get(paths[0]) is not component:
                continue
            for path in paths:
                del self._mounted[path]
            if (owner := component._owned_services) is not None:
                self.services.cancel(owner)
            with self.failures:
                component.on_unmount()

    def close(self) -> None:
        self.closed = True
        self.hide_removed({})
        self._unmount(list(_placements(self._mounted).items()))
