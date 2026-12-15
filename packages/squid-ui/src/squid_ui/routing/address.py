"""Typed relative addresses layered over the shared route pattern engine.

A callable signature declares required path parameters and optional query parameters.
One optional parameter can be encoded as a fragment. This layer validates addresses
without importing screens, Discord, or an HTTP framework. Integer parameters are
positive IDs; controls can choose different converters for counters or other state.
"""

import inspect
import re
from collections.abc import Mapping
from dataclasses import dataclass
from functools import partial
from types import UnionType
from typing import Any, Literal, TypeAliasType, get_args, get_origin
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit
from uuid import UUID

from squid_ui.errors import SquidUiError
from squid_ui.routing.pattern import Converter, RoutePattern


class InvalidAddress(SquidUiError, ValueError):
    """A relative address or its arguments do not match the route contract."""


@dataclass(frozen=True, slots=True)
class AddressParts:
    """A validated relative address before a route interprets its parameter values."""

    path: str
    query: Mapping[str, str]
    fragment: str | None

    @classmethod
    def parse(cls, address: str) -> AddressParts:
        if not address.startswith("/") or address.startswith("//") or any(c.isspace() for c in address):
            msg = "Expected a relative address"
            raise InvalidAddress(msg)
        parsed = urlsplit(address)
        if "%" in parsed.path:
            msg = "Escaped paths are unsupported"
            raise InvalidAddress(msg)
        if "#" in parsed.fragment or re.search(r"%(?![0-9a-fA-F]{2})", address):
            msg = "Invalid address encoding"
            raise InvalidAddress(msg)
        try:
            pairs = parse_qsl(parsed.query, keep_blank_values=True, strict_parsing=True, errors="strict")
            fragment = unquote(parsed.fragment, errors="strict") if "#" in address else None
        except ValueError as error:
            msg = "Invalid address encoding"
            raise InvalidAddress(msg) from error
        query = dict(pairs)
        if len(query) != len(pairs):
            msg = "Duplicate query parameter"
            raise InvalidAddress(msg)
        return cls(parsed.path, query, fragment)

    def format(self) -> str:
        """Encode query values and the optional fragment for transport."""
        address = self.path
        if self.query:
            address += "?" + urlencode(self.query)
        if self.fragment is not None:
            address += "#" + quote(self.fragment, safe="")
        return address


class AddressRoute:
    """Compile a callable's address parameters independently of its invocation."""

    @classmethod
    def _parameter_type(cls, annotation: object) -> tuple[object, bool]:
        """Resolve aliases and optionality once when registering a parameter."""
        if isinstance(annotation, TypeAliasType):
            return cls._parameter_type(annotation.__value__)
        if get_origin(annotation) is UnionType:
            arguments = get_args(annotation)
            if len(arguments) == 2 and type(None) in arguments:
                value_type = next(argument for argument in arguments if argument is not type(None))
                return cls._parameter_type(value_type)[0], True
        elif any(annotation is kind for kind in (int, bool, UUID)) or (
            get_origin(annotation) is Literal and all(isinstance(value, str) for value in get_args(annotation))
        ):
            return annotation, False
        msg = "Unsupported route parameter type"
        raise ValueError(msg)

    @staticmethod
    def _decode(value: str, annotation: object) -> object:
        if annotation is int:
            try:
                identifier = int(value) if re.fullmatch(r"[0-9]+", value) else 0
            except ValueError as error:
                msg = "ID exceeds the integer digit limit"
                raise InvalidAddress(msg) from error
            if identifier <= 0:
                msg = "IDs must be positive integers"
                raise InvalidAddress(msg)
            return identifier
        if annotation is UUID:
            try:
                return UUID(value)
            except ValueError as error:
                msg = "Invalid UUID"
                raise InvalidAddress(msg) from error
        if annotation is bool and value in ("true", "false"):
            return value == "true"
        if get_origin(annotation) is Literal and value in get_args(annotation):
            return value
        msg = "Invalid parameter value"
        raise InvalidAddress(msg)

    @staticmethod
    def _encode(value: object) -> str:
        return str(value).lower() if isinstance(value, bool) else str(value)

    def __init__(
        self, path: str, signature: inspect.Signature, annotations: Mapping[str, Any], *, fragment: str | None = None
    ) -> None:
        if not re.fullmatch(r"/(?:[a-z][a-z0-9-]*|\{[a-z_]+\})(?:/(?:[a-z][a-z0-9-]*|\{[a-z_]+\}))*", path):
            msg = "Invalid route path"
            raise ValueError(msg)
        segments = tuple(path[1:].split("/"))
        parameters = tuple(segment[1:-1] for segment in segments if segment.startswith("{"))
        declared = signature.parameters
        if len(set(parameters)) != len(parameters) or not set(parameters) <= declared.keys():
            msg = "Every path parameter must be a callable parameter, exactly once"
            raise ValueError(msg)
        types = {name: self._parameter_type(annotations.get(name)) for name in declared}
        self.optional = frozenset(name for name, (_, optional) in types.items() if optional)
        if fragment is not None:
            parameter = declared.get(fragment)
            if parameter is None or fragment in parameters or parameter.default is not None:
                msg = "Fragment must name a non-path parameter with a None default"
                raise ValueError(msg)
            if fragment not in self.optional:
                msg = "Fragment parameter must have an optional type"
                raise ValueError(msg)
        self.converters = {
            name: Converter(name, r"[^/]+", partial(self._decode, annotation=annotation), self._encode)
            for name, (annotation, _) in types.items()
        }
        defaults: dict[str, object] = {}
        for name, parameter in declared.items():
            if parameter.kind not in (parameter.POSITIONAL_OR_KEYWORD, parameter.KEYWORD_ONLY):
                msg = "Route parameters must be named, without *args or **kwargs"
                raise ValueError(msg)
            annotation, optional = types[name]
            literals = get_args(annotation)
            if name == fragment and "" in literals:
                msg = f"Fragment {name!r} cannot be empty"
                raise ValueError(msg)
            if name in parameters:
                if any(not value or re.search(r"[/#?%\s]", value) for value in literals):
                    msg = f"Path parameter {name!r} must fit in one unescaped segment"
                    raise ValueError(msg)
                if parameter.default is not parameter.empty or name in self.optional:
                    msg = "Path parameters must be required"
                    raise ValueError(msg)
            elif parameter.default is parameter.empty:
                msg = "Query parameters must have defaults"
                raise ValueError(msg)
            else:
                # Omission is the only representation of None.
                if optional and parameter.default is not None:
                    msg = f"Optional parameter {name!r} must default to None"
                    raise ValueError(msg)
                if not optional:
                    self._validate(name, parameter.default)
                defaults[name] = parameter.default
        self.signature = signature
        # A reloaded module creates new type aliases even when the underlying
        # argument types and accepted addresses have not changed.
        self._parameters = tuple((p.name, p.kind, p.default, types[p.name]) for p in declared.values())
        self.fragment = fragment
        self.defaults = defaults
        self.query = tuple(name for name in declared if name not in parameters and name != fragment)
        # Broad segment patterns preserve conservative ambiguity rejection: paths
        # cannot depend on conversion failure to choose a different endpoint.
        self.pattern = RoutePattern(
            path[1:], separator="/", parameter_converters={name: self.converters[name] for name in parameters}
        )

    def accepts_same_arguments(self, other: AddressRoute) -> bool:
        """Whether a replacement handler preserves argument binding and address decoding."""
        return self._parameters == other._parameters and self.fragment == other.fragment

    def decode(self, parts: AddressParts, path_arguments: Mapping[str, Any]) -> dict[str, Any]:
        """Combine matched path values with validated query and fragment values."""
        if parts.query.keys() - set(self.query):
            msg = "Unknown query parameter"
            raise InvalidAddress(msg)
        if parts.fragment is not None and (self.fragment is None or not parts.fragment):
            msg = "Unexpected or empty fragment"
            raise InvalidAddress(msg)
        values = {**self.defaults, **path_arguments}
        if parts.fragment:
            name = self.fragment
            assert name is not None
            values[name] = self.converters[name].parse(parts.fragment)
        for name, value in parts.query.items():
            values[name] = self.converters[name].parse(value)
        return values

    def _validate(self, name: str, value: object) -> None:
        converter = self.converters[name]
        msg = f"Invalid route argument {name!r}"
        try:
            parsed = converter.parse(converter.build(value))
        except ValueError as error:
            raise InvalidAddress(msg) from error
        if parsed != value:
            raise InvalidAddress(msg)

    def arguments(self, args: tuple[object, ...], kwargs: dict[str, object]) -> dict[str, Any]:
        """Bind Python arguments, rejecting values that cannot round-trip through the address."""
        bound = self.signature.bind(*args, **kwargs)
        bound.apply_defaults()
        for name, value in bound.arguments.items():
            if value is None and name in self.optional:
                continue
            self._validate(name, value)
        return dict(bound.arguments)

    def build(self, /, *args: object, **kwargs: object) -> str:
        """Build an address, omitting default query values and absent fragments."""
        values = self.arguments(args, kwargs)
        path = "/" + self.pattern.build(**{name: values[name] for name in self.pattern.params})
        query = {
            name: self.converters[name].build(values[name])
            for name in self.query
            if values[name] != self.defaults[name]
        }
        fragment = None
        if self.fragment is not None and values[self.fragment] is not None:
            fragment = self.converters[self.fragment].build(values[self.fragment])
        return AddressParts(path, query, fragment).format()
