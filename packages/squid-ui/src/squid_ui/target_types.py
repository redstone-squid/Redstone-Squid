"""Dependency-leaf vocabulary shared by portable nodes, the planner, and target packages."""

from collections.abc import Iterator
from dataclasses import dataclass, fields, is_dataclass
from enum import Enum, StrEnum
from typing import ClassVar, Generic, TypeVar, override

from squid_ui.errors import LayoutInvariantError


class Axis(str):
    """An open resource name measured using a target's counting rules."""

    DISPLAY_TEXT: ClassVar[Axis]
    COMPONENTS: ClassVar[Axis]
    ATTACHMENTS: ClassVar[Axis]
    ROWS: ClassVar[Axis]
    CONTROLS: ClassVar[Axis]

    @property
    def value(self) -> str:
        return str(self)


Axis.DISPLAY_TEXT = Axis("display_text")
Axis.COMPONENTS = Axis("components")
Axis.ATTACHMENTS = Axis("attachments")
Axis.ROWS = Axis("rows")
Axis.CONTROLS = Axis("controls")


class Capability(StrEnum):
    """Shared semantic capabilities; targets may add their own native string tags."""

    ACTIONS_BUTTONS = "actions.buttons"
    ACTIONS_ENTITY = "actions.entity"
    ACTIONS_SELECT = "actions.select"
    FORMS_MODAL = "forms.modal"
    FORMS_INLINE = "forms.inline"
    LAYOUT_CONTAINER = "layout.container"
    LAYOUT_ALERT = "layout.alert"
    LAYOUT_CARD = "layout.card"
    LAYOUT_CAROUSEL = "layout.carousel"
    LAYOUT_GALLERY = "layout.gallery"
    LAYOUT_SECTION = "layout.section"
    LAYOUT_SEMANTIC = "layout.semantic"
    LAYOUT_TABLE = "layout.table"


class Unset(Enum):
    """The type of `UNSET`, for annotating a parameter that a `ui.defaults` rule can fill in."""

    UNSET = "unset"


UNSET = Unset.UNSET
"""An argument the author left out, as opposed to one they set to its usual value."""


@dataclass(frozen=True, slots=True)
class ExtensionKind[PayloadT = object, ResourceT = object]:
    """Identify an extension and relate its authored payload to its prepared resource type.

    Declare a module-level constant beside its adapter. The name is the stable wire
    identifier and contributes to the extension's capability string; type parameters
    check the payload/resource pairing without changing that encoding.
    """

    name: str

    @override
    def __str__(self) -> str:
        return self.name


class RenderTarget:
    """Marker for portable values renderable by every semantic target."""


# Explicit variance also preserves these constraints when Component inherits Renderable.
RenderTargetT = TypeVar("RenderTargetT", contravariant=True, default=RenderTarget)
ContextT = TypeVar("ContextT", contravariant=True, default=object)


class Renderable(Generic[RenderTargetT, ContextT]):
    """A value whose accepted protocol target is tracked by the type checker."""

    __slots__ = ()
    """Empty, so a `slots=True` node subclass really is slotted.

    A base without `__slots__` grants every subclass a `__dict__`, which silently defeated
    the `@dataclass(frozen=True, slots=True)` on every node in the package.
    """

    def _accepts_context(self, context: ContextT, /) -> None:
        del context

    def _accepts_target(self, target: RenderTargetT, /) -> None:
        del target


# Field names that suggest a class holds child nodes it never declared.
_CHILD_FIELD_NAMES = frozenset({"children", "node", "nodes", "primary", "alternates", "fallback", "variants"})


@dataclass(frozen=True, slots=True)
class Structure:
    """The fields of a UI class that hold other UI values.

    A class declares this as ``STRUCTURE`` so layout rewriting, planning, and selectors walk
    the same edges. Subclasses inherit it. A class without one is a leaf. Layout rewriting
    rebuilds nodes with ``dataclasses.replace``, so a class with layout fields must be a dataclass.

    Attributes:
        layout: Fields holding one layout node, a tuple of them, or None, in display order.
        nested: ``(field, child)`` pairs for a tuple of records whose ``child`` field holds
            layout nodes, such as each item's children in ``Items.items``.
        query: Selector edges in display order, when they differ from the layout and nested
            fields. Selectors also visit records and fields that layout rewriting leaves
            alone, such as a section's heading.
    """

    layout: tuple[str, ...] = ()
    nested: tuple[tuple[str, str], ...] = ()
    query: tuple[str, ...] | None = None

    def child_fields(self, *, query_only: bool = False) -> tuple[str, ...]:
        """Names of declared child fields, optionally restricted to selector-visible edges."""
        if query_only and self.query is not None:
            return self.query
        layout = (*self.layout, *(field for field, _ in self.nested))
        return layout if self.query is None else tuple(dict.fromkeys((*self.query, *layout)))

    @classmethod
    def children(cls, node: object, *, query_only: bool = False) -> Iterator[tuple[str, object]]:
        """Yield named edges, including selector-hidden presentations during validation."""
        for name in cls.of(node).child_fields(query_only=query_only):
            value = getattr(node, name)
            if isinstance(value, tuple | list):
                yield from ((f"{name}.{index}", item) for index, item in enumerate(value))
            elif value is not None:
                yield name, value

    @classmethod
    def of(cls, value: object) -> Structure:
        """Return the structure declared by ``value``'s class, or an empty one for a leaf.

        Raises:
            LayoutInvariantError: A dataclass `Renderable` without a declaration has a field
                named like a child slot, so treating it as a leaf would hide its children.
        """
        structure = getattr(type(value), "STRUCTURE", None)
        if structure is not None:
            return structure
        if isinstance(value, Renderable) and is_dataclass(value):
            undeclared = _CHILD_FIELD_NAMES.intersection(field.name for field in fields(value))
            if undeclared:
                names = ", ".join(sorted(undeclared))
                message = f"{type(value).__name__} has unregistered layout fields: {names}; declare STRUCTURE"
                raise LayoutInvariantError(message)
        return _LEAF


_LEAF = Structure()
