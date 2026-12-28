"""Render asynchronous values without moving presentation concerns into reactivity."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from math import isfinite
from typing import Any, Literal, Protocol, Self, cast, overload, override

from squid_reactivity import Reactive, state
from squid_reactivity.resources import (
    AtomicResource,
    AtomicResourceDescriptor,
    AtomicResourceStatus,
    Failed,
    Pending,
    PendingMode,
    ReactiveStateOwner,
    Ready,
    Resource,
    ResourceDescriptor,
    ResourceNotReadyError,
    ResourceStatus,
)
from squid_ui import chrome
from squid_ui._context import use
from squid_ui.authoring.semantic import LayoutNode, Tone
from squid_ui.content.text import TextLike
from squid_ui.factories import action, action_row, stack, status
from squid_ui.interactions import PressEvent
from squid_ui.target_types import RenderTarget

__all__ = [
    "AtomicResource",
    "AtomicResourceStatus",
    "Failed",
    "Failure",
    "Pending",
    "PendingMode",
    "Ready",
    "Resource",
    "ResourceNotReadyError",
    "ResourceStatus",
    "UIResource",
    "resource",
]


@dataclass(frozen=True, slots=True)
class Failure:
    """The failed attempt and a handler that requests another load."""

    error: Exception
    retry: Callable[[PressEvent[Any]], Awaitable[None]]


class _Progress(Reactive):
    """Only readers of this pending generation need to repaint at a deadline."""

    elapsed: float = state(0.0)

    def __init__(self, pending: Pending[Any]) -> None:
        self.pending = pending
        self.delays: set[float] = set()


# Only read the node type here. Resource itself is invariant because replace() accepts T.
class _Readable[T](Protocol):
    @property
    def value(self) -> T: ...


class UIResource[T](Resource[T]):
    """A resource declared with ui.resource in explicit pending mode."""

    _progress: _Progress | None = None

    @property
    def progress(self) -> _Progress | None:
        """Indicator deadlines for the generation being presented."""
        return self._progress if self._progress is not None and self._progress.pending is self.status else None

    async def _retry(self, event: PressEvent[Any]) -> None:
        if isinstance(self.status, Failed):
            self.invalidate()

    @overload
    def render[R: RenderTarget, C](
        self: _Readable[LayoutNode[R, C]],
        *,
        loading: LayoutNode[R, C] | None = None,
        refreshing: LayoutNode[R, C] | None = None,
        error: TextLike | Callable[[Failure], LayoutNode[R, C]] | None = None,
        delay: float = 0.2,
        keep_previous: bool = True,
        retry_key: str | None = None,
    ) -> LayoutNode[R, C]: ...

    @overload
    def render[R: RenderTarget, C](
        self,
        render: Callable[[T], LayoutNode[R, C]],
        *,
        loading: LayoutNode[R, C] | None = None,
        refreshing: LayoutNode[R, C] | None = None,
        error: TextLike | Callable[[Failure], LayoutNode[R, C]] | None = None,
        delay: float = 0.2,
        keep_previous: bool = True,
        retry_key: str | None = None,
    ) -> LayoutNode[R, C]: ...

    def render[R: RenderTarget, C](
        self,
        render: Callable[[T], LayoutNode[R, C]] | None = None,
        *,
        loading: LayoutNode[R, C] | None = None,
        refreshing: LayoutNode[R, C] | None = None,
        error: TextLike | Callable[[Failure], LayoutNode[R, C]] | None = None,
        delay: float = 0.2,
        keep_previous: bool = True,
        retry_key: str | None = None,
    ) -> LayoutNode[R, C]:
        """Render a node or map the loaded value to one.

        The rest of the screen appears immediately. Delay is in seconds.
        Set keep_previous=False if previous content or its actions become
        invalid during refresh. A text error includes a local Retry button.
        """
        if delay < 0 or not isfinite(delay):
            msg = "delay must be finite and nonnegative"
            raise ValueError(msg)

        self.observe()
        result = self.status
        if not isinstance(result, Pending):
            self._progress = None

        def present(value: T) -> LayoutNode[R, C]:
            return render(value) if render is not None else cast(LayoutNode[R, C], value)

        if isinstance(result, Ready):
            return present(result.value)

        content = present(result.previous.value) if keep_previous and result.previous is not None else None
        labels = use(chrome.current, default=chrome.default)
        if isinstance(result, Failed):
            if callable(error):
                problem = error(Failure(result.error, self._retry))
            else:
                problem = stack(
                    status(error or labels.load_failed, tone=Tone.WARNING),
                    action_row(action(labels.retry, self._retry, key=retry_key or f"{self.address.name}-retry")),
                )
            return stack(content, problem)

        if self._progress is None or self._progress.pending is not result:
            self._progress = _Progress(result)
        indicator = refreshing if content is not None else loading or status(labels.loading)
        if indicator is not None and delay > self._progress.elapsed:
            self._progress.delays.add(delay)
            indicator = None
        if indicator is None and content is not None:
            return content
        return stack(content, indicator)


class _UIDescriptor[Owner: ReactiveStateOwner, T](ResourceDescriptor[Owner, T]):
    resource_type = UIResource

    @overload
    def __get__(self, instance: None, owner: type | None = None) -> Self: ...

    @overload
    def __get__(self, instance: Owner, owner: type | None = None) -> UIResource[T]: ...

    @override
    def __get__(self, instance: Owner | None, owner: type | None = None) -> Self | UIResource[T]:
        if instance is None:
            return self
        return cast(UIResource[T], super().__get__(instance, owner))


@overload
def resource[Owner: ReactiveStateOwner, T](
    loader: Callable[[Owner], Awaitable[T]], /, *, pending: Literal[PendingMode.ATOMIC]
) -> AtomicResourceDescriptor[Owner, T]: ...


@overload
def resource[Owner: ReactiveStateOwner, T](
    loader: Callable[[Owner], Awaitable[T]], /, *, pending: Literal[PendingMode.EXPLICIT] = PendingMode.EXPLICIT
) -> _UIDescriptor[Owner, T]: ...


@overload
def resource[Owner: ReactiveStateOwner, T](
    *, pending: Literal[PendingMode.ATOMIC]
) -> Callable[[Callable[[Owner], Awaitable[T]]], AtomicResourceDescriptor[Owner, T]]: ...


@overload
def resource[Owner: ReactiveStateOwner, T](
    *, pending: Literal[PendingMode.EXPLICIT] = PendingMode.EXPLICIT
) -> Callable[[Callable[[Owner], Awaitable[T]]], _UIDescriptor[Owner, T]]: ...


def resource(
    loader: Callable[[Any], Awaitable[Any]] | None = None, /, *, pending: PendingMode = PendingMode.EXPLICIT
) -> Any:
    """Cache an async loader per owner. Explicit resources support render()."""
    descriptor = AtomicResourceDescriptor if pending is PendingMode.ATOMIC else _UIDescriptor
    return descriptor if loader is None else descriptor(loader)
