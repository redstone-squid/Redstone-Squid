"""Say where a component or element is, as a tuple of steps from the outside in."""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import NamedTuple, Self, TypeIs, override
from uuid import UUID

type Key = str | int | UUID
"""A name the author gave an element, such as the ID of the record it shows."""


class Position(NamedTuple):
    """Where an element without a key is, such as the second menu or the only heading of its container."""

    kind: str
    index: int | None = None

    @override
    def __str__(self) -> str:
        return f"@{self.kind}" if self.index is None else f"@{self.kind}-{self.index}"


class Wrapped(NamedTuple):
    """An adaptation such as ``unbreakable()`` around the element with this key."""

    key: Key

    @override
    def __str__(self) -> str:
        return f"@wrapped:{self.key}"


type Step = Key | Position | Wrapped
type Path = tuple[Step, ...]


def authored(step: Step) -> TypeIs[Key]:
    """Whether the author wrote this step."""
    return not isinstance(step, Position | Wrapped)


def path_text(path: Path) -> str:
    """Show a path to people."""
    return "/".join(map(str, path))


def sort_key(path: Path) -> tuple[str, ...]:
    """Order paths whose steps have different types."""
    return tuple([step if isinstance(step, str) else str(step) for step in path])


def encode(step: Step) -> str:
    """Write a step for use in an ID. Steps that read differently make different IDs."""
    if not authored(step):
        return str(step)
    return re.sub(r"[%./@]", lambda found: f"%{ord(found[0]):02X}", str(step))


class ComponentPath(tuple[Step, ...]):
    """Where a component is placed: the key it has in its parent, after its parent's own path."""

    __slots__ = ()

    def child(self, key: Step) -> Self:
        return type(self)((*self, key))

    def ancestors(self) -> Iterator[Self]:
        """Every enclosing placement, from the parent to the root."""
        for length in range(len(self) - 1, -1, -1):
            yield type(self)(self[:length])

    @override
    def __str__(self) -> str:
        return ".".join(map(encode, self)) or "$"


ROOT = ComponentPath()


@dataclass(frozen=True, slots=True)
class ElementName:
    """What remembered state and controls call an element, whatever containers it moves between.

    `path` is its key, or its position in `scope`, the component, `scope` or contextual content that draws it.
    """

    scope: Path = ()
    path: Path = ()

    def id(self, *parts: Step) -> str:
        """Make an ID for the element, or for the part of it that `parts` names."""
        return ".".join((*map(encode, self.scope), "/".join(map(encode, self.path)), *map(encode, parts)))
