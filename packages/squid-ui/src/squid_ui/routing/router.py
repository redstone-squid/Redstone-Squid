"""One endpoint registry for addressable UI operations and screen openings."""

import inspect
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any, Concatenate, cast, get_type_hints, overload

from squid_ui.errors import LayoutInvariantError
from squid_ui.routing.address import AddressParts, AddressRoute, InvalidAddress
from squid_ui.routing.controls import RouteRef
from squid_ui.routing.pattern import RouteTable

CONTROL_PREFIX = "ui:"
TAKEOVER_PREFIX = "ui>"
"""Marks a control whose screen replaces the private message it was pressed on."""

type Proceed = Callable[[], Awaitable[Any]]
type Middleware[Context, Meta] = Callable[[Context, RouteMatch[Context, Meta], Proceed], Awaitable[Any]]


@dataclass(frozen=True, slots=True)
class RouteMatch[Context, Meta]:
    endpoint: Endpoint[Context, Meta, ...]
    arguments: Mapping[str, Any]


class Endpoint[Context, Meta, **P]:
    """A stable, typed endpoint. Direct calls use the same middleware as address dispatch.

    `meta` is whatever the route declared, for the adapter's middleware to interpret.
    """

    def __init__(
        self,
        router: Router[Context, Meta],
        path: str,
        handler: Any,
        fragment: str | None,
        meta: Meta | None,
        group: RouteGroup[Context, Meta] | None,
    ) -> None:
        self.router = router
        self.path = path
        self.group = group
        self.owner: type[Any] | None = None
        self._bind(handler, fragment, meta)

    def _bind(self, handler: Any, fragment: str | None, meta: Meta | None) -> None:
        is_classmethod = isinstance(handler, classmethod)
        function = handler.__func__ if is_classmethod else handler
        parameters = tuple(inspect.signature(function).parameters.values())
        implicit = 2 if is_classmethod else 1
        if len(parameters) < implicit or any(
            p.kind not in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD) for p in parameters[:implicit]
        ):
            message = f"route {self.path!r} must accept its request context positionally"
            raise ValueError(message)
        signature = inspect.Signature(parameters[implicit:])
        address = AddressRoute(self.path, signature, get_type_hints(function), fragment=fragment)
        if hasattr(self, "address_route") and not address.accepts_same_arguments(self.address_route):
            message = "Reloading an endpoint cannot change its address parameters"
            raise ValueError(message)
        self.address_route = address
        self.meta = meta
        self.function = function
        self.is_classmethod = is_classmethod

    def __set_name__(self, owner: type[Any], name: str) -> None:
        self.owner = owner

    def address(self, /, *args: P.args, **kwargs: P.kwargs) -> str:
        return self.address_route.build(*args, **kwargs)

    def to(self, /, *args: P.args, **kwargs: P.kwargs) -> RouteRef:
        """Point a control at this endpoint. A screen it opens gets its own message."""
        return RouteRef(self.custom_id(*args, **kwargs))

    def takeover(self, /, *args: P.args, **kwargs: P.kwargs) -> RouteRef:
        """Like `to`, but the opened screen replaces the private message holding the control.

        On a message others can see it opens separately, as `to` does. The replaced
        screen loses unsaved state.
        """
        return RouteRef(self.takeover_id(*args, **kwargs))

    def custom_id(self, /, *args: P.args, **kwargs: P.kwargs) -> str:
        """Encode the canonical address for a persistent control."""
        return self._control(CONTROL_PREFIX, self.address(*args, **kwargs))

    def takeover_id(self, /, *args: P.args, **kwargs: P.kwargs) -> str:
        """Like `custom_id`, but the opened screen replaces the private message holding the control.

        On a message others can see it opens separately, as `custom_id` does. The replaced
        screen loses unsaved state.
        """
        return self._control(TAKEOVER_PREFIX, self.address(*args, **kwargs))

    @staticmethod
    def _control(prefix: str, address: str) -> str:
        custom_id = prefix + address
        if len(custom_id) > 100:
            message = "Persistent control address exceeds the 100-character custom ID limit"
            raise LayoutInvariantError(message)
        return custom_id

    async def __call__(self, request: Context, /, *args: P.args, **kwargs: P.kwargs) -> Any:
        arguments = self.address_route.arguments(args, kwargs)
        return await self.router.dispatch(request, RouteMatch(self, arguments))


@dataclass(frozen=True, slots=True)
class _Declare[Context, Meta]:
    router: Router[Context, Meta]
    path: str
    fragment: str | None
    meta: Meta | None
    group: RouteGroup[Context, Meta] | None = None

    @overload
    def __call__[**P](
        self, handler: Callable[Concatenate[type[Any], Context, P], Awaitable[Any]], /
    ) -> Endpoint[Context, Meta, P]: ...

    @overload
    def __call__[**P](
        self, handler: Callable[Concatenate[Context, P], Awaitable[Any]], /
    ) -> Endpoint[Context, Meta, P]: ...

    def __call__(self, handler: Any, /) -> Endpoint[Context, Meta, ...]:
        return self.router._register(self.path, handler, self.fragment, self.meta, self.group)


class AddressRegistry[Context, Meta]:
    """Resolve addresses against the currently registered endpoints."""

    def __init__(self) -> None:
        self._table = RouteTable[Endpoint[Context, Meta, ...]]()

    def resolve(self, address: str) -> RouteMatch[Context, Meta]:
        parts = AddressParts.parse(address)
        found = self._table.match(parts.path[1:])
        if found is None:
            message = "Unknown UI address"
            raise InvalidAddress(message)
        endpoint, arguments = found
        return RouteMatch(endpoint, endpoint.address_route.decode(parts, arguments))


class Router[Context, Meta](AddressRegistry[Context, Meta]):
    """Own endpoint identities, typed addresses, and the middleware invocation chain.

    Freeze after importing endpoint modules. Redeclaration replaces handlers on stable
    handles, but cannot change address parameters or add endpoints after freezing.
    Adapters supply request contexts and middleware for acknowledgement and delivery.
    """

    def __init__(self) -> None:
        super().__init__()
        self._endpoints: dict[str, Endpoint[Context, Meta, ...]] = {}
        self._middleware: list[Middleware[Context, Meta]] = []
        self._groups: dict[str, RouteGroup[Context, Meta]] = {}
        self._frozen = False

    def route(self, path: str, *, fragment: str | None = None, meta: Meta | None = None) -> _Declare[Context, Meta]:
        return _Declare(self, path, fragment, meta)

    def group(self, prefix: str) -> RouteGroup[Context, Meta]:
        if prefix not in self._groups:
            if self._frozen:
                message = "Routes are frozen"
                raise RuntimeError(message)
            if not prefix.startswith("/") or prefix.endswith("/"):
                message = "Group prefixes must start with / and have no trailing slash"
                raise ValueError(message)
            self._groups[prefix] = RouteGroup(self, prefix)
        return self._groups[prefix]

    def add_middleware(self, middleware: Middleware[Context, Meta]) -> None:
        if self._frozen:
            message = "Routes are frozen"
            raise RuntimeError(message)
        self._middleware.append(middleware)

    def _register(
        self, path: str, handler: Any, fragment: str | None, meta: Meta | None, group: RouteGroup[Context, Meta] | None
    ) -> Endpoint[Context, Meta, ...]:
        if endpoint := self._endpoints.get(path):
            if endpoint.group is not group:
                message = f"Reloading {path!r} cannot change its middleware group"
                raise ValueError(message)
            endpoint._bind(handler, fragment, meta)
            return endpoint
        if self._frozen:
            message = "Routes are frozen"
            raise RuntimeError(message)
        endpoint = Endpoint(self, path, handler, fragment, meta, group)
        self._table.add(endpoint.address_route.pattern, endpoint)
        self._endpoints[path] = endpoint
        return endpoint

    def freeze(self) -> None:
        self._frozen = True

    def endpoints(self) -> tuple[Endpoint[Context, Meta, ...], ...]:
        return tuple(self._endpoints.values())

    async def dispatch(self, request: Context, match: str | RouteMatch[Context, Meta]) -> Any:
        """Invoke an address directly or dispatch a match inspected by the caller."""
        if isinstance(match, str):
            match = self.resolve(match)
        endpoint = match.endpoint
        if endpoint.router is not self:
            message = "Endpoint belongs to another router"
            raise ValueError(message)
        function, owner, is_classmethod = endpoint.function, endpoint.owner, endpoint.is_classmethod
        callback = cast(Callable[..., Awaitable[Any]], function)
        middleware = (*self._middleware, *(endpoint.group.middleware if endpoint.group is not None else ()))

        async def invoke(index: int) -> Any:
            if index == len(middleware):
                if is_classmethod:
                    if owner is None:
                        message = "Class endpoint has not been bound to its owner"
                        raise RuntimeError(message)
                    return await callback(owner, request, **match.arguments)
                return await callback(request, **match.arguments)
            called = False
            active = True

            async def proceed() -> Any:
                nonlocal called
                if called or not active:
                    message = "Middleware proceed must be called once during its invocation"
                    raise RuntimeError(message)
                called = True
                return await invoke(index + 1)

            try:
                return await middleware[index](request, match, proceed)
            finally:
                active = False

        return await invoke(0)


class RouteGroup[Context, Meta]:
    """A path prefix and middleware within the owning router's registry."""

    def __init__(self, router: Router[Context, Meta], prefix: str) -> None:
        self.router = router
        self.prefix = prefix
        self.middleware: list[Middleware[Context, Meta]] = []
        self._middleware_keys: dict[str, int] = {}

    def route(self, path: str, *, fragment: str | None = None, meta: Meta | None = None) -> _Declare[Context, Meta]:
        return _Declare(self.router, self.prefix + path, fragment, meta, self)

    def add_middleware(self, middleware: Middleware[Context, Meta], *, key: str | None = None) -> None:
        if key is not None and key in self._middleware_keys:
            self.middleware[self._middleware_keys[key]] = middleware
            return
        if self.router._frozen:
            message = "Routes are frozen"
            raise RuntimeError(message)
        if key is not None:
            self._middleware_keys[key] = len(self.middleware)
        self.middleware.append(middleware)


class MountedRouter[Context, Meta](AddressRegistry[Context, Meta]):
    """Publish extension-owned endpoints as one address table per client."""

    def __init__(self) -> None:
        super().__init__()
        self._mounted: frozenset[Endpoint[Context, Meta, ...]] = frozenset()
        self._extensions: dict[str, tuple[Endpoint[Context, Meta, ...], ...]] = {}

    def mount(self, extension: str, *endpoints: Endpoint[Context, Meta, ...]) -> None:
        if extension in self._extensions:
            message = f"Routes already mounted for {extension}"
            raise ValueError(message)
        self._replace({**self._extensions, extension: endpoints})

    def unmount(self, extension: str) -> None:
        if extension in self._extensions:
            self._replace({key: value for key, value in self._extensions.items() if key != extension})

    def _replace(self, extensions: dict[str, tuple[Endpoint[Context, Meta, ...], ...]]) -> None:
        table = RouteTable[Endpoint[Context, Meta, ...]]()
        for endpoints in extensions.values():
            for endpoint in endpoints:
                table.add(endpoint.address_route.pattern, endpoint)
        self._extensions = extensions
        self._mounted = frozenset(self.endpoints())
        self._table = table

    def endpoints(self) -> tuple[Endpoint[Context, Meta, ...], ...]:
        return tuple(endpoint for routes in self._extensions.values() for endpoint in routes)

    async def dispatch(self, request: Context, match: str | RouteMatch[Context, Meta]) -> Any:
        """Only dispatch endpoints still mounted on this client."""
        if isinstance(match, str):
            match = self.resolve(match)
        elif match.endpoint not in self._mounted:
            message = "Endpoint is not mounted on this client"
            raise InvalidAddress(message)
        return await match.endpoint.router.dispatch(request, match)
