"""Coordinate service owners in a mounted component tree, shutting down descendants first."""

from squid_ui.runtime.services.host import ServiceFailure, UIExecutionHost
from squid_ui.runtime.services.owner import ServiceOwner
from squid_ui.runtime.services.runs import ServiceRun, _owns_current_activity, _wait_ready


class ServiceLifecycle:
    """Coordinate services across the committed component tree.

    A retiring child may still use its ancestors' services during cleanup. Record those
    dependencies against the actual activations before removing the child's placements.
    """

    def __init__(self, host: UIExecutionHost | None, on_error: ServiceFailure | None) -> None:
        self.host = host
        self.on_error = on_error
        self._owners: dict[ServiceOwner, None] = {}
        self._retiring_children: dict[ServiceRun, set[ServiceRun]] = {}

    def validate(self) -> UIExecutionHost:
        """Check that services have a running host before delivering the tree."""
        if self.host is None:
            message = "components with owned services require a UIExecutionHost"
            raise RuntimeError(message)
        self.host._require_running()
        return self.host

    def activate(self, owner: ServiceOwner) -> None:
        self._owners[owner] = None
        owner.activate(self.validate(), on_error=self.on_error)

    def retire_before(self, child: ServiceOwner, ancestor: ServiceOwner) -> None:
        """Keep ancestor runs available for a departing child's asynchronous cleanup."""
        if child is ancestor or not child.active or not ancestor.active:
            return
        children = {run for run in child._active_runs() if not run._execution.done}
        if children:
            for run in ancestor._active_runs():
                if not run._execution.done:
                    self._retiring_children.setdefault(run, set()).update(children)

    def cancel(self, owner: ServiceOwner) -> None:
        if owner.active:
            runs = owner._active_runs()
            dependencies = {
                child for run in runs for child in self._retiring_children.get(run, ()) if not child._execution.done
            }
            # Shared placements can imply opposite ancestry. Honor the already scheduled
            # order for those runs while retaining every independent cleanup dependency.
            owner._cancel_after_runs(dependencies, inferred=True)
            for run in runs:
                self._retiring_children.pop(run, None)

    async def wait_ready(self) -> None:
        # Capture the runs now so a remount during the wait belongs to the next call.
        runs = tuple(run for owner in self._owners if owner.active for run in owner._active_runs())
        await _wait_ready(runs)

    def check_wait(self) -> None:
        """Reject service activity that would wait for its own component's shutdown."""
        if _owns_current_activity(run for owner in self._owners for run in owner._unfinished_runs()):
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
        self._owners = {owner: None for owner in self._owners if owner.active or owner._retired}
        self._retiring_children = {
            run: unfinished
            for run, children in self._retiring_children.items()
            if not run._execution.done and (unfinished := {child for child in children if not child._execution.done})
        }
        if errors:
            message = "component service shutdown failed"
            raise ExceptionGroup(message, errors)
