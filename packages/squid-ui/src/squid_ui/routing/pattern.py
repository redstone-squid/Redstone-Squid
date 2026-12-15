"""Transport-independent route patterns, parameter converters, and endpoint matching."""

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from string import Formatter
from typing import Any


@dataclass(frozen=True, slots=True)
class Converter:
    """How one parameter is spelled in an id, and what it is in Python."""

    name: str
    pattern: str
    """Regex source matching this parameter's segment. Must not match the route separator."""
    parse: Callable[[str], Any]
    build: Callable[[Any], str]


@dataclass(frozen=True, slots=True)
class _Literal:
    text: str


@dataclass(frozen=True, slots=True)
class _Param:
    name: str
    converter: Converter


type _Segment = _Literal | _Param


def _segments(
    fmt: str,
    separator: str,
    converters: Mapping[str, Converter],
    parameters: Mapping[str, Converter],
) -> tuple[_Segment, ...]:
    """Split literal text only. Separators inside fields belong to the formatter."""
    segments: list[_Segment] = [_Literal("")]
    seen: set[str] = set()
    for text, name, spec, conversion in Formatter().parse(fmt):
        # Escaped braces come back as separate fragments of the same literal.
        head, *rest = text.split(separator)
        if head:
            last = segments[-1]
            if isinstance(last, _Param):
                message = f"route {fmt!r}: parameter {last.name!r} must occupy a whole segment"
                raise ValueError(message)
            segments[-1] = _Literal(last.text + head)
        segments.extend(map(_Literal, rest))
        if name is None:
            continue
        if segments[-1] != _Literal(""):
            message = f"route {fmt!r}: parameter {name!r} must occupy a whole segment"
            raise ValueError(message)
        if not name.isidentifier():
            message = f"route {fmt!r}: {name!r} is not a usable parameter name"
            raise ValueError(message)
        if name in seen:
            message = f"route {fmt!r}: parameter {name!r} appears more than once"
            raise ValueError(message)
        if conversion:
            message = f"route {fmt!r}: parameter {name!r} may not carry a conversion"
            raise ValueError(message)
        converter = parameters.get(name) if name in parameters and not spec else converters.get(spec or "str")
        if converter is None:
            message = f"route {fmt!r}: parameter {name!r} names unknown converter {spec!r}"
            raise ValueError(message)
        segments[-1] = _Param(name, converter)
        seen.add(name)

    for index, segment in enumerate(segments, start=1):
        if isinstance(segment, _Literal) and not segment.text:
            message = f"route {fmt!r}: segment {index} is empty"
            raise ValueError(message)
    return tuple(segments)


def _intersect(left: _Segment, right: _Segment) -> bool:
    """Whether two segments admit any common text."""
    match left, right:
        case _Literal(), _Literal():
            return left.text == right.text
        case _Literal(), _Param():
            return re.fullmatch(right.converter.pattern, left.text) is not None
        case _Param(), _Literal():
            return re.fullmatch(left.converter.pattern, right.text) is not None
        case _:
            # Arbitrary converter regexes cannot be compared exactly. Treat unknown
            # intersections as overlaps rather than making dispatch order significant.
            return True


@dataclass(frozen=True, slots=True)
class RoutePattern:
    """Compile whole-segment parameters for matching and reverse generation.

    Double braces for literal braces. Each field occupies an entire segment.
    Adapters choose the separator and converters. Tables reject potentially
    overlapping routes so dispatch never depends on registration order.
    """

    format: str
    aliases: tuple[str, ...] = ()
    separator: str = field(default=":", kw_only=True)
    converter_types: Mapping[str, Converter] = field(default_factory=dict, kw_only=True, repr=False, hash=False)
    parameter_converters: Mapping[str, Converter] = field(default_factory=dict, kw_only=True, repr=False, hash=False)
    segments: tuple[_Segment, ...] = field(init=False, repr=False)
    params: tuple[str, ...] = field(init=False)
    converters: tuple[Converter, ...] = field(init=False, repr=False)
    """Parallel to `params`."""
    pattern: re.Pattern[str] = field(init=False)
    anonymous: str = field(init=False, repr=False)
    """This route's pattern source with its groups made non-capturing.

    A router alternates these into one template: named groups from different routes would
    collide, and the parameters are read back by re-matching the individual route anyway.
    """
    _alias_routes: tuple[RoutePattern, ...] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        if not self.format:
            message = "a route needs a non-empty format"
            raise ValueError(message)
        if len(self.separator) != 1 or self.separator in "{}":
            message = "Route separator must be one character other than a brace"
            raise ValueError(message)
        converters = {
            "str": Converter("str", f"[^{re.escape(self.separator)}]+", str, str),
            **self.converter_types,
        }
        segments = _segments(self.format, self.separator, converters, self.parameter_converters)
        object.__setattr__(self, "segments", segments)
        object.__setattr__(self, "params", tuple(s.name for s in segments if isinstance(s, _Param)))
        object.__setattr__(self, "converters", tuple(s.converter for s in segments if isinstance(s, _Param)))
        separator = re.escape(self.separator)
        object.__setattr__(
            self,
            "pattern",
            re.compile(
                separator.join(
                    re.escape(s.text) if isinstance(s, _Literal) else f"(?P<{s.name}>{s.converter.pattern})"
                    for s in segments
                )
            ),
        )
        object.__setattr__(
            self,
            "anonymous",
            separator.join(
                re.escape(s.text) if isinstance(s, _Literal) else f"(?:{s.converter.pattern})" for s in segments
            ),
        )
        alias_routes = tuple(
            RoutePattern(
                alias,
                separator=self.separator,
                converter_types=self.converter_types,
                parameter_converters=self.parameter_converters,
            )
            for alias in self.aliases
        )
        object.__setattr__(self, "_alias_routes", alias_routes)
        if not alias_routes:
            return

        canonical_signature = {s.name: s.converter.name for s in segments if isinstance(s, _Param)}
        variants = (self, *alias_routes)
        for alias in alias_routes:
            alias_signature = {s.name: s.converter.name for s in alias.segments if isinstance(s, _Param)}
            if alias_signature != canonical_signature:
                message = (
                    f"route {self.format!r}: alias {alias.format!r} must carry the same parameters and converters; "
                    f"expected {canonical_signature}, got {alias_signature}"
                )
                raise ValueError(message)
        for index, left in enumerate(variants):
            for right in variants[index + 1 :]:
                if left._overlaps_format(right):
                    message = (
                        f"route {self.format!r}: formats {left.format!r} and {right.format!r} overlap; "
                        "one id could decode through both"
                    )
                    raise ValueError(message)
        object.__setattr__(self, "anonymous", "|".join(f"(?:{route.anonymous})" for route in variants))

    def build(self, /, **params: object) -> str:
        """Build a canonical ID from exactly the declared parameter names.

        Converter output must match the route's pattern, which rejects empty segments,
        separators, and unsupported representations. Adapters may additionally validate
        Python input types and impose length limits.
        """
        expected = set(self.params)
        if params.keys() != expected:
            missing = expected - params.keys()
            unknown = params.keys() - expected
            detail = ", ".join(
                part
                for part in (
                    f"missing {sorted(missing)}" if missing else "",
                    f"unknown {sorted(unknown)}" if unknown else "",
                )
                if part
            )
            message = f"route {self.format!r} takes {list(self.params)}: {detail}"
            raise ValueError(message)
        parts = tuple(s.text if isinstance(s, _Literal) else s.converter.build(params[s.name]) for s in self.segments)
        route_id = self.separator.join(parts)
        if any(not part or self.separator in part for part in parts) or not self.pattern.fullmatch(route_id):
            message = f"route {self.format!r} cannot match the id it built from {params!r}: {route_id!r}"
            raise ValueError(message)
        return route_id

    def match(self, route_id: str) -> dict[str, Any] | None:
        """The parameters ``route_id`` carries, or None when it belongs to another route."""
        for variant in (self, *self._alias_routes):
            if (params := variant._match_format(route_id)) is not None:
                return params
        return None

    def _match_format(self, route_id: str) -> dict[str, Any] | None:
        """Match just this format. A table indexes the aliases separately."""
        found = self.pattern.fullmatch(route_id)
        if found is None:
            return None
        params: dict[str, Any] = {}
        try:
            for name, converter in zip(self.params, self.converters, strict=True):
                value = found[name]
                if not value or self.separator in value:
                    return None
                params[name] = converter.parse(value)
        except ValueError:
            # A converter's pattern admitted something its parse rejects.
            return None
        return params

    def _overlaps_format(self, other: RoutePattern) -> bool:
        """Whether the canonical formats of two routes admit a common id."""
        if self.separator != other.separator:
            message = "Cannot compare routes with different separators"
            raise ValueError(message)
        if len(self.segments) != len(other.segments):
            return False
        return all(_intersect(left, right) for left, right in zip(self.segments, other.segments, strict=True))

    def canonical_starts_with(self, segment: str) -> bool:
        """Whether the canonical format starts with exactly the literal ``segment``."""
        first = self.segments[0]
        return isinstance(first, _Literal) and first.text == segment

    def accepts_first_segment(self, segment: str) -> bool:
        """Whether the canonical format or an alias can start with ``segment``."""
        literal = _Literal(segment)
        return any(_intersect(route.segments[0], literal) for route in (self, *self._alias_routes))

    def overlaps(self, other: RoutePattern) -> bool:
        """Whether the canonical formats or aliases can accept the same ID.

        Literal intersections are exact. Parameter pairs conservatively overlap,
        even when their converters might accept disjoint sets of values.
        """
        return any(
            left._overlaps_format(right)
            for left in (self, *self._alias_routes)
            for right in (other, *other._alias_routes)
        )


class RouteTable[Endpoint]:
    """Resolve unambiguous patterns to adapter-owned endpoints.

    Endpoints can be stable handles whose handlers are rebound after registration.
    Adapters own freezing and replacement rules; the table only owns route identity.
    """

    def __init__(self) -> None:
        self._separator: str | None = None
        self._by_first: dict[str, list[tuple[RoutePattern, Endpoint]]] = {}
        self._fallback: list[tuple[RoutePattern, Endpoint]] = []

    def add(self, pattern: RoutePattern, endpoint: Endpoint) -> None:
        if self._separator is not None and self._separator != pattern.separator:
            message = "Cannot compare routes with different separators"
            raise ValueError(message)

        # Variants already exclude one another. Check all of them against the
        # table before publishing any, so an alias conflict leaves it unchanged.
        variants = (pattern, *pattern._alias_routes)
        for variant in variants:
            first = variant.segments[0]
            candidates = (
                (self._by_first.get(first.text, ()), self._fallback)
                if isinstance(first, _Literal)
                else (*self._by_first.values(), self._fallback)
            )
            for group in candidates:
                for existing, _ in group:
                    if variant._overlaps_format(existing):
                        message = f"route {variant.format!r} overlaps the already-registered {existing.format!r}"
                        raise ValueError(message)

        self._separator = pattern.separator
        for variant in variants:
            first = variant.segments[0]
            bucket = self._by_first.setdefault(first.text, []) if isinstance(first, _Literal) else self._fallback
            bucket.append((variant, endpoint))

    def match(self, value: str) -> tuple[Endpoint, dict[str, Any]] | None:
        if self._separator is None:
            return None
        first = value.partition(self._separator)[0]
        for group in (self._by_first.get(first, ()), self._fallback):
            for pattern, endpoint in group:
                arguments = pattern._match_format(value)
                if arguments is not None:
                    return endpoint, arguments
        return None
