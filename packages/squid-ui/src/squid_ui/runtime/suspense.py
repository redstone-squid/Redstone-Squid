"""Show a fallback while part of a message finishes loading."""

from collections.abc import Awaitable, Callable
from typing import override

from squid_reactivity import state, untracked
from squid_reactivity.resources import resource
from squid_ui.authoring.semantic import DocumentLike
from squid_ui.runtime.definition import Component
from squid_ui.target_types import RenderTarget


class Suspense[RenderTargetT: RenderTarget = RenderTarget, ContextT = object](Component[RenderTargetT, ContextT]):
    """Show a fallback while the child loads, instead of holding back the whole message.

    A frontend normally finishes every ``on_load`` and atomic resource before it shows
    anything. Below a Suspense, that work waits until the rest has been delivered, and
    ``fallback`` stands in for the child meanwhile. A child with nothing left to load
    appears at once. Once the child has appeared, later loads inside it hold the message
    as usual until the Suspense is placed again. A failed load is raised where the child
    would be, so an enclosing ErrorBoundary can catch it.
    """

    # Set by expansion: the child's loader needs the context the child renders in.
    _reactive_internal_attributes = Component._reactive_internal_attributes | {"_settle"}
    _settle: Callable[[], Awaitable[None]] | None = None

    def __init__(
        self, child: Component[RenderTargetT, ContextT], fallback: DocumentLike[RenderTargetT, ContextT]
    ) -> None:
        self.child = child
        self.fallback = fallback

    @staticmethod
    def load[TargetT: RenderTarget, LoadContextT](
        load: Callable[[], Awaitable[DocumentLike[TargetT, LoadContextT]]],
        fallback: DocumentLike[TargetT, LoadContextT],
    ) -> Suspense[TargetT, LoadContextT]:
        """Show ``fallback`` until ``load`` returns the content to show instead.

        ``load`` runs once, the first time the Suspense is placed. It may construct components.
        """
        return Suspense(_Loaded(load), fallback)

    @override
    def render(self) -> DocumentLike[RenderTargetT, ContextT]:
        return self.child

    @resource
    async def loaded(self) -> None:
        """Ready once the child's loads finish; the frontend settles it after delivery."""
        if self._settle is not None:
            # A child that has appeared stays, even when what its loads read changes.
            with untracked():
                await self._settle()

    @override
    def on_unmount(self) -> None:
        # The next placement shows the fallback again, and a failed load is retried.
        self.loaded.invalidate()


class _Loaded[RenderTargetT: RenderTarget, ContextT](Component[RenderTargetT, ContextT]):
    """Render what an async function returned."""

    _content: DocumentLike[RenderTargetT, ContextT] | None = state(None, opaque=True)

    def __init__(self, load: Callable[[], Awaitable[DocumentLike[RenderTargetT, ContextT]]]) -> None:
        self._load = load

    @override
    async def on_load(self) -> None:
        self._content = await self._load()

    @override
    def render(self) -> DocumentLike[RenderTargetT, ContextT]:
        assert self._content is not None
        return self._content
