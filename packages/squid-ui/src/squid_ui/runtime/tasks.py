"""Task ancestry and the optional AnyIO execution backend."""

from collections.abc import Generator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from anyio.abc import TaskGroup as TaskGroup
    from anyio.abc import TaskStatus as TaskStatus


class _UnavailableBackend:
    def __getattr__(self, name: str) -> Any:
        message = "install squid-ui[services] to run services and cleanup"
        raise RuntimeError(message)


try:
    import anyio
except ImportError:
    anyio = cast(Any, _UnavailableBackend())


def task_is_within(runner_ids: set[int]) -> bool:
    """Return whether the current AnyIO task or one of its ancestors is a named runner."""
    if not runner_ids:
        return False

    # Task groups decide ownership. Context variables come from whoever submits the
    # work, which can be a service handing a job to an application task group (or vice versa).
    parents = {task.id: task.parent_id for task in anyio.get_running_tasks()}
    current: int | None = anyio.get_current_task().id
    while current is not None:
        if current in runner_ids:
            return True
        current = parents.get(current)
    return False


@contextmanager
def unwrap_single_error() -> Generator[None]:
    """Route a task group's lone ordinary exception by type, preserving cancellation and multiple failures."""
    try:
        yield
    except BaseExceptionGroup as group:
        error: BaseException = group
        while isinstance(error, BaseExceptionGroup) and len(error.exceptions) == 1:
            error = error.exceptions[0]
        if isinstance(error, Exception) and not isinstance(error, BaseExceptionGroup):
            raise error from None
        raise
