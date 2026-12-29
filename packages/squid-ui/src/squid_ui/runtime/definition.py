"""The component authoring contract and its render-local context.

Components describe layout, expose lifecycle hooks, and declare service ownership.
Tree expansion and caching live in the runtime's execution modules.
"""

from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass
from itertools import count
from typing import (
    Any,
    ClassVar,
    Generic,
    Never,
    Protocol,
    Self,
    TypeVar,
    cast,
    dataclass_transform,
    override,
)

from squid_reactivity import Reactive, state
from squid_ui._context import Factory, Plugins, rendering
from squid_ui._placements import PlacementScopes
from squid_ui.authoring.semantic import EVALUATING_CONTEXTUAL, Boundary, DocumentLike
from squid_ui.context_keys import ExtensionPoint
from squid_ui.errors import LayoutInvariantError
from squid_ui.paths import ComponentPath, Key, Position
from squid_ui.runtime.arguments import Arguments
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


class StatelessComponent(Renderable[RenderTargetT, ContextT], ABC, Generic[RenderTargetT, ContextT]):
    """Inline layout that shares its enclosing component's context and control keys.

    Construct it in render(). Keep state, resources and lifecycle hooks on the
    enclosing Component and pass in values and callbacks. Inline layout
    renders whenever its parent renders.
    """

    __slots__ = ()

    @abstractmethod
    def render(self) -> DocumentLike[RenderTargetT, ContextT]:
        """Return layout synchronously without changing state."""


@dataclass(frozen=True, slots=True, eq=False)
class Description(Renderable[RenderTargetT, ContextT], Generic[RenderTargetT, ContextT]):
    """What a render gets when it creates a component: the class and arguments, but no instance.

    Type checkers see the component itself. The runtime finds or creates the instance after the render.
    """

    component: type[Component[RenderTargetT, ContextT]]
    arguments: Mapping[str, object]

    def keyed(self, key: Key) -> Boundary[RenderTargetT, ContextT]:
        """Name the place of the component, as `Component.keyed` does."""
        return Boundary(cast(Component[RenderTargetT, ContextT], self), key)

    def create(self) -> Component[RenderTargetT, ContextT]:
        return self.component(**self.arguments)

    def __getattr__(self, name: str) -> Never:
        message = (
            f"{self.component.__name__}.{name} is not available in the render that creates the component. "
            "To use a component from its parent, create it in setup() and keep it."
        )
        raise AttributeError(message)


@dataclass_transform(field_specifiers=(state,))
class Component(Reactive, Renderable[RenderTargetT, ContextT], ABC, Generic[RenderTargetT, ContextT]):
    """A reusable part of an interface, combining state with a render method.

    Annotations without a `state` are the component's arguments, as in a dataclass::

        class Counter(ui.Component):
            step: int
            count: int = ui.state(0)

    Those after `_: KW_ONLY` are passed by name, which lets a subclass add a required one.

    render describes the current layout without changing state. State changes
    request another render, but planning and delivery belong to the frontend.

    A parent can create such a child in its render. The first one at a place starts a component, and
    later ones of the same class only give it their arguments, so it keeps its state until a render leaves
    it out. Its place is its key, or else its position among the unkeyed children of its class. A class
    with its own __init__ must be created during setup or actions instead, as must any child that the
    parent reads or calls. Return those directly or include them in layout containers.

    A child's keys are separate from its parent's and siblings', so children can use the
    same names. Each instance keeps its identity when reordered under the same parent. Use
    child.keyed("name") for one stable across new instances or process restarts. Keys
    identify placements; they never recover another instance's state.
    An instance may have several placements in one runtime, sharing state and lifecycle
    while each placement renders in its own context and keeps its own layout state.

    A mounted frontend calls on_load before the first render. Once delivery
    succeeds, ComponentRuntime mounts added components and unmounts removed ones;
    owned services run for that mounted lifetime. Calling render_component_tree
    directly only expands the layout and does not run these lifecycle steps.
    """

    _arguments: ClassVar[Arguments] = Arguments()
    _has_own_init: ClassVar[bool] = False
    """Whether the class or a base wrote its __init__, which leaves its annotations as plain type hints."""

    def __init_subclass__(cls, **kwargs: Any) -> None:
        if "__init__" in vars(cls):
            cls._has_own_init = True
        if not cls._has_own_init:
            cls._arguments = cls._arguments.extended_by(cls)
        super().__init_subclass__(**kwargs)

    def __new__(cls, *args: Any, **kwargs: Any) -> Self:
        if EVALUATING_CONTEXTUAL.get() or (rendering() and cls._has_own_init):
            message = (
                f"{cls.__name__} was constructed during rendering or layout evaluation. Render can create a "
                "component without its own __init__. Create and keep others during setup or an action."
            )
            raise LayoutInvariantError(message)
        if rendering():
            return cast(Self, Description(cls, cls._arguments.bind(cls, args, kwargs)))
        instance = super().__new__(cls, *args, **kwargs)
        vars(instance)["_composition_key"] = Position("component", next(_COMPONENT_KEYS))
        return instance

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self._arguments.assign(self, self._arguments.bind(type(self), args, kwargs))
        self.setup()

    @override
    def __setattr__(self, name: str, value: Any) -> None:
        if name in self._arguments and not self._has_own_init:
            message = f"{type(self).__name__}.{name} is an argument, so only whoever creates the component sets it"
            raise AttributeError(message)
        super().__setattr__(name, value)

    def setup(self) -> None:
        """Create children, sources and refs once, for a class without its own __init__.

        Arguments may change later, so read them where they are needed rather than copying them here.
        """

    _composition_key: Position
    _runtime: RuntimeOwner | None = None
    _parent: AnyComponent | None = None
    _owned_services: ServiceOwner | None = None
    _plugins: Plugins | None = None
    _ownership_sealed: bool = False
    _loaded: bool = False
    """Whether this instance's :meth:`on_load` has completed. Owned by the frontend."""
    _state_revision: int = 0
    """Bumped when a transaction rolls back this instance's state, so cached renders stop matching."""
    _reactive_internal_attributes = frozenset(
        {"_runtime", "_parent", "_plugins", "_owned_services", "_ownership_sealed", "_loaded", "_state_revision"}
    )

    @override
    def on_state_rollback(self) -> None:
        self._state_revision += 1

    def _seal_ownership(self) -> None:
        """Freeze the component's declarations at the first render."""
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

    def keyed(self, key: Key) -> Boundary[RenderTargetT, ContextT]:
        """Place this instance under a key of your choice.

        Return an immutable reference without modifying or cloning the component.
        Keys must be unique within each parent. Distinct keys can place one instance
        twice under a parent.
        Replacing an instance at a key mounts the replacement;
        its state is not copied from the previous component.
        """
        return Boundary(self, key)

    async def on_load(self) -> None:
        """Prepare the first useful render, once per successfully loaded instance.

        Required database or network work may await here. Data that changes while
        the instance lives belongs in an atomic resource, and optional enrichment in
        an explicit one. Loading may be speculative and starts no owned services.
        Failure permits retry on the next delivery attempt.
        Reads here are untracked, so watch() establishes no subscription.
        """

    def on_mount(self) -> None:
        """Run when the first placement of this instance enters the delivered tree."""

    def on_show(self, placement: ComponentPath) -> None:
        """Run after delivery when this placement's first fragment appears."""

    def on_hide(self, placement: ComponentPath) -> None:
        """Run when this placement's last delivered fragment leaves, before unmount."""

    def on_unmount(self) -> None:
        """Run when the last placement leaves the delivered tree or the frontend finishes."""

    def _plugin_setup(self) -> Plugins:
        if self._ownership_sealed or rendering() or EVALUATING_CONTEXTUAL.get():
            msg = "install() and contribute() must be called before rendering"
            raise RuntimeError(msg)
        if self._plugins is None:
            self._plugins = Plugins()
        return self._plugins

    def contribute[T](self, point: ExtensionPoint[T], value: T) -> None:
        """Add a value for this component and its descendants during setup."""
        self._plugin_setup().contribute(point, value)

    def install(self, *factories: Factory) -> None:
        """Build shared plugins once during setup, before the first render.

        Pass zero-argument classes or functions together in one call. Factories
        may use other declarations in this installation, in any order. The
        component and its descendants can use them in renders and handlers.
        Managed services start on mount, just like services declared with own().
        """
        with self._plugin_setup().install(factories) as exports:
            services = tuple(value for value in exports if isinstance(value, ManagedService))
            if services:
                owner = self._owned_services or ServiceOwner()
                owner.own_all(services)
                self._owned_services = owner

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
