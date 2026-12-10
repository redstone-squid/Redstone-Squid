"""Mount component instances and track the visibility of their delivered placements."""

from collections.abc import Mapping
from types import MappingProxyType

from squid_ui.runtime.definition import AnyComponent
from squid_ui.runtime.services.lifecycle import ServiceLifecycle


def _depth(path: str) -> int:
    return 0 if path == "$" else path.count(".") + 1


def _placements(components: Mapping[str, AnyComponent]) -> dict[AnyComponent, list[str]]:
    by_instance: dict[AnyComponent, list[str]] = {}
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
        self._mounted: dict[str, AnyComponent] = {}
        self._visible: dict[str, AnyComponent] = {}
        self.components = MappingProxyType(self._mounted)
        self.visible = MappingProxyType(self._visible)
        self._errors: list[Exception] = []

    def hide_removed(self, desired: Mapping[str, AnyComponent]) -> None:
        for path, component in sorted(self._visible.items(), key=lambda item: (_depth(item[0]), item[0]), reverse=True):
            if desired.get(path) is component or self._visible.get(path) is not component:
                continue
            del self._visible[path]
            try:
                component.on_hide(path)
            except Exception as error:
                self._errors.append(error)

    def show_added(self, desired: Mapping[str, AnyComponent]) -> None:
        for path, component in sorted(desired.items(), key=lambda item: (_depth(item[0]), item[0])):
            if self.closed:
                return
            if self._visible.get(path) is component:
                continue
            self._visible[path] = component
            try:
                component.on_show(path)
            except Exception as error:
                self._errors.append(error)

    def apply_delta(
        self, removed: tuple[tuple[str, AnyComponent], ...], added: tuple[tuple[str, AnyComponent], ...]
    ) -> None:
        """Apply edits when each affected instance has one placement and has not moved."""
        self._unmount([(component, [path]) for path, component in removed])
        self._mount([(component, [path]) for path, component in added])

    def reconcile(self, desired: Mapping[str, AnyComponent]) -> None:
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

    def _mount(self, added: list[tuple[AnyComponent, list[str]]]) -> None:
        for component, paths in sorted(added, key=lambda item: min(map(_depth, item[1]))):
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
                self._errors.append(error)

    def _retire_services(self, component: AnyComponent, paths: list[str]) -> None:
        owner = component._owned_services
        if owner is None:
            return
        for path in paths:
            while path != "$":
                path = path.rsplit(".", 1)[0] if "." in path else "$"
                ancestor = self._mounted.get(path)
                if ancestor is not None and ancestor._owned_services is not None:
                    self.services.retire_before(owner, ancestor._owned_services)

    def _unmount(self, removed: list[tuple[AnyComponent, list[str]]]) -> None:
        # Capture ancestry from the delivered placements before any hook can change them.
        for component, paths in removed:
            self._retire_services(component, paths)
        for component, paths in sorted(removed, key=lambda item: max(map(_depth, item[1])), reverse=True):
            # A previous hook can finish the runtime and unmount the remaining instances.
            if self._mounted.get(paths[0]) is not component:
                continue
            for path in paths:
                del self._mounted[path]
            if (owner := component._owned_services) is not None:
                self.services.cancel(owner)
            try:
                component.on_unmount()
            except Exception as error:
                self._errors.append(error)

    def close(self) -> None:
        self.closed = True
        self.hide_removed({})
        self._unmount(list(_placements(self._mounted).items()))

    def take_errors(self) -> ExceptionGroup[Exception] | None:
        if self._errors:
            errors, self._errors = self._errors, []
            return ExceptionGroup("component lifecycle hooks failed", errors)
        return None
