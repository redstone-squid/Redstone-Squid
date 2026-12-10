"""Coordinate service owners in a mounted component tree, shutting down descendants first."""

from squid_ui.runtime.services.host import ServiceFailure, UIExecutionHost
from squid_ui.runtime.services.owner import ServiceOwner
from squid_ui.runtime.services.runs import _owns_current_activity, _wait_ready


class ServiceLifecycle:
    """Coordinate services across the committed component tree.

    Each owner is tracked with the path of the component that activated it until it is
    inactive and its cancelled runs have been awaited. Descendant runs finish cleanup
    before an ancestor's services are cancelled, so children can still use
    parent-provided services while shutting down.
    """

    def __init__(self, host: UIExecutionHost | None, on_error: ServiceFailure | None) -> None:
        self.host = host
        self.on_error = on_error
        # Removed components keep their path here while their cleanup may still need an ancestor.
        self._owners: dict[ServiceOwner, str] = {}

    def validate(self) -> UIExecutionHost:
        """Check that services have a running host before delivering the tree."""
        if self.host is None:
            message = "components with owned services require a UIExecutionHost"
            raise RuntimeError(message)
        self.host._require_running()
        return self.host

    def activate(self, owner: ServiceOwner, path: str) -> None:
        self._owners[owner] = path
        owner.activate(self.validate(), on_error=self.on_error)

    def cancel(self, owner: ServiceOwner) -> None:
        path = self._owners.get(owner)
        descendants = (
            ()
            if path is None
            else tuple(
                child
                for child, child_path in self._owners.items()
                if child is not owner and (path == "$" or child_path.startswith(f"{path}."))
            )
        )
        owner.cancel(after=descendants)

    async def wait_ready(self) -> None:
        # Capture the runs now so a remount during the wait belongs to the next call.
        runs = tuple(run for owner in self._owners if owner.active for run in owner._ready_runs())
        await _wait_ready(runs)

    def check_wait(self) -> None:
        """Reject service activity that would wait for its own component's shutdown."""
        if any(owner._owns_activity() for owner in self._owners):
            message = "service activity cannot await its own component's shutdown"
            raise RuntimeError(message)

    async def wait(self, *, allow_reentry: bool) -> None:
        # Capture every owner's runs before awaiting any cleanup: another waiter or
        # remount may change the owner while an earlier one is still stopping.
        pending = tuple((owner, owner._shutdown_snapshot()) for owner in self._owners if owner._retired)
        if _owns_current_activity(run for _, snapshot in pending for run in snapshot.pending):
            if allow_reentry:
                return
            message = "service activity cannot await its own component's shutdown"
            raise RuntimeError(message)
        errors: list[Exception] = []
        for owner, snapshot in pending:
            try:
                await owner._wait(snapshot)
            except Exception as error:
                errors.append(error)
        # Release owners whose cleanup finished, even if another owner failed.
        self._owners = {owner: path for owner, path in self._owners.items() if owner.active or owner._retired}
        if errors:
            message = "component service shutdown failed"
            raise ExceptionGroup(message, errors)
