"""The component authoring contract and its render-local context.

Components describe layout, expose lifecycle hooks, and declare service ownership.
Tree expansion and caching live in the runtime's execution modules.
"""

from abc import ABC, abstractmethod
from contextvars import ContextVar
from itertools import count
from typing import Any, ClassVar, Generic, Protocol, Self, TypeVar, cast, overload, override

from squid_reactivity import Reactive
from squid_ui._placements import PlacementScopes
from squid_ui.authoring.semantic import EVALUATING_CONTEXTUAL, Boundary, DocumentLike
from squid_ui.context_keys import ContextKey
from squid_ui.errors import LayoutInvariantError
from squid_ui.runtime.services import ManagedService, ServiceOwner
from squid_ui.target_types import Renderable, RenderTarget

type AnyComponent = Component[Any, Any]
"""A mounted component for any render target.

`Component`'s `RenderTargetT` defaults, so a bare `Component` annotation means `Component[RenderTarget]`
and rejects every other target -- including `Self` inside `Component`'s own methods. The tree
machinery holds components for whatever target the caller mounted, so it says so, in the
same spirit as `AnyTarget`.
"""


class RuntimeOwner(Protocol):
    @property
    def placements(self) -> PlacementScopes: ...

    def claim(self, component: AnyComponent) -> None: ...


_CURRENT_CONTEXT: ContextVar[dict[ContextKey[Any], object] | None] = ContextVar(
    "squid_ui_component_context", default=None
)


class _Missing:
    __slots__ = ()


_MISSING = _Missing()


ContextT = TypeVar("ContextT", contravariant=True, default=object)

RenderTargetT = TypeVar("RenderTargetT", contravariant=True, default=RenderTarget)
"""The dialects a component's rendered nodes can be drawn in.

Declared the old way, and contravariant on purpose, in a file that otherwise uses PEP 695.
`RenderTargetT` reaches `Component` through `DocumentLike[RenderTargetT, ContextT]`, which is contravariant
because `Renderable` puts the render target in a parameter position -- and neither pyrefly nor
basedpyright infers variance through that nesting. PEP 695 has no syntax for declaring variance,
so this is the only way to preserve portable-component substitution.
"""


_COMPONENT_KEYS = count()


class _ContextReader:
    __slots__ = ()

    @overload
    def inject[ValueT](self, key: ContextKey[ValueT]) -> ValueT: ...

    @overload
    def inject[ValueT](self, key: ContextKey[ValueT], default: ValueT) -> ValueT: ...

    def inject[ValueT](self, key: ContextKey[ValueT], default: ValueT | _Missing = _MISSING) -> ValueT:
        """Read the nearest provided value while rendering."""
        context = _CURRENT_CONTEXT.get()
        if context is not None and key in context:
            return cast(ValueT, context[key])
        if not isinstance(default, _Missing):
            return default
        message = f"no value was provided for context key {key.name!r}"
        raise LookupError(message)


class StatelessComponent(_ContextReader, Renderable[RenderTargetT, ContextT], ABC, Generic[RenderTargetT, ContextT]):
    """Inline layout that shares its enclosing component's context and control keys.

    Construct it in render(). Keep state, resources and lifecycle hooks on the
    enclosing Component and pass in values and callbacks. With memo=True,
    equality must cover every input, including callback behavior.
    """

    __slots__ = ()

    _memo: ClassVar[bool] = False

    def __init_subclass__(cls, *, memo: bool | None = None, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        # A slots dataclass rebuilds the class without replaying class keywords.
        if memo is not None:
            cls._memo = memo

    @abstractmethod
    def render(self) -> DocumentLike[RenderTargetT, ContextT]:
        """Return layout synchronously without changing state."""


class Component(Reactive, _ContextReader, Renderable[RenderTargetT, ContextT], ABC, Generic[RenderTargetT, ContextT]):
    """A reusable part of an interface, combining state with a render method.

    render describes the current layout without changing state. State changes
    request another render, but planning and delivery belong to the frontend.
    Create and retain children during setup or actions, then return them directly or
    include them in layout containers. Component construction during rendering is forbidden.
    Each child instance has an automatic namespace, stable across reordering under the
    same parent. Use child.keyed("name") for a namespace stable across new instances or
    process restarts. Keys identify placements; they never recover another instance's state.
    Both forms prefix control and presentation keys so children can share local names.
    An instance may have several placements in one runtime, sharing state and lifecycle
    while each placement renders in its own context and keeps its own layout state.

    A mounted frontend calls on_load before the first render. Once delivery
    succeeds, ComponentRuntime mounts added components and unmounts removed ones;
    owned services run for that mounted lifetime. Calling render_component_tree
    directly only expands the layout and does not run these lifecycle steps.
    """

    def __new__(cls, *args: Any, **kwargs: Any) -> Self:
        if _CURRENT_CONTEXT.get() is not None or EVALUATING_CONTEXTUAL.get():
            message = (
                f"{cls.__name__} was constructed during rendering or layout evaluation. "
                "Create and retain child components during setup or an action; render only places them."
            )
            raise LayoutInvariantError(message)
        instance = super().__new__(cls, *args, **kwargs)
        vars(instance)["_composition_key"] = f"child-{next(_COMPONENT_KEYS)}"
        return instance

    _composition_key: str
    _runtime: RuntimeOwner | None = None
    _parent: AnyComponent | None = None
    _owned_services: ServiceOwner | None = None
    _ownership_sealed: bool = False
    _loaded: bool = False
    """Whether this instance's :meth:`on_load` has completed. Owned by the frontend."""
    _state_revision: int = 0
    """Bumped when a transaction rolls back this instance's state, so cached renders stop matching."""
    _reactive_internal_attributes = frozenset(
        {"_runtime", "_parent", "_owned_services", "_ownership_sealed", "_loaded", "_state_revision"}
    )

    @override
    def on_state_rollback(self) -> None:
        self._state_revision += 1

    def _seal_ownership(self) -> None:
        """Reject further ``own`` calls once this instance has rendered."""
        self._ownership_sealed = True
        if self._owned_services is not None:
            self._owned_services.seal()

    def _detach(self, runtime: RuntimeOwner) -> None:
        """Forget ``runtime`` and the parent it placed this instance under, unless another runtime claimed it."""
        if self._runtime is runtime:
            self._runtime = None
            self._parent = None

    event_frontend: ClassVar[str | None] = None
    """An explicit dispatch requirement; None leaves the component portable."""

    @abstractmethod
    def render(self) -> DocumentLike[RenderTargetT, ContextT]:
        """Return the current layout synchronously, without changing state."""

    def keyed(self, key: str | int) -> Boundary[RenderTargetT, ContextT]:
        """Place this instance under an explicit control and presentation namespace.

        Return an immutable reference without modifying or cloning the component.
        Use unique, nonempty keys without dots within each parent. The root
        reserves ``$``. Distinct keys can place one instance twice under a parent.
        Replacing an instance at a key mounts the replacement;
        its state is not copied from the previous component.
        """
        return Boundary(self, str(key))

    async def on_load(self) -> None:
        """Prepare the first useful render, once per successfully loaded instance.

        Required database or network work may await here. Optional enrichment
        belongs in a resource with useful initial content. Loading may be
        speculative and starts no owned services. Failure permits retry on the
        next delivery attempt.
        Reads here are untracked, so watch() establishes no subscription.
        """

    def on_mount(self) -> None:
        """Run when the first placement of this instance enters the delivered tree."""

    def on_show(self, placement: str) -> None:
        """Run after delivery when this placement's first fragment appears."""

    def on_hide(self, placement: str) -> None:
        """Run when this placement's last delivered fragment leaves, before unmount."""

    def on_unmount(self) -> None:
        """Run when the last placement leaves the delivered tree or the frontend finishes."""

    def own[ServiceT: ManagedService](self, service: ServiceT) -> ServiceT:
        """Give this component a service to run while it's mounted.

        Call this during setup, before the first render. It returns the same instance,
        ready to store on the component and share through ``provide``. The service
        starts after a successful delivery and stops when the component unmounts.

        Remounting uses the same instance and starts a fresh run after cleanup finishes.
        """
        if self._ownership_sealed:
            msg = "component service ownership must be declared before rendering"
            raise RuntimeError(msg)
        if self._owned_services is None:
            self._owned_services = ServiceOwner()
        return self._owned_services.own(service)

    def provide[ValueT](self, key: ContextKey[ValueT], value: ValueT) -> None:
        """Provide a value to descendants for this render.

        Providing a service shares access; it neither owns nor starts the service.
        Descendants can receive it before its run is ready.
        """
        context = _CURRENT_CONTEXT.get()
        if context is None:
            message = "provide() is only available while rendering"
            raise RuntimeError(message)
        context[key] = value
