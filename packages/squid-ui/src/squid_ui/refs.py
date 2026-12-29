"""Names for elements that a component wants to point at later."""

from dataclasses import dataclass, field, replace
from typing import Self

from squid_ui.paths import Key


@dataclass(frozen=True, slots=True)
class Ref:
    """Points at the element drawn with it as ``ref=``.

    Declare it on a component, attach it in render, and use it in place of the element.
    Keys after it find an element inside that one, each looked up inside the one before::

        class Results(ui.Component):
            rows = ui.ref()

            def render(self):
                return ui.paginated(*(ui.paragraph(row.name, key=row.id) for row in ...), key="rows", ref=self.rows)

            async def _add(self, event):
                ...
                event.reveal(self.rows, new.id)
                event.reveal(self.rows, new.id, "price")

    A key matches the next element that has one, however many without a key are in between.
    It does not reach into a child component, which has keys of its own.

    Each instance of the component gets its own ref. A ref holds no results: `LayoutContext.plan`
    looks them up.
    """

    _token: object = field(default_factory=object, repr=False)
    _owner: object = field(default=None, repr=False)
    _name: str = field(default="ref", compare=False)

    def __set_name__(self, owner: type, name: str) -> None:
        object.__setattr__(self, "_name", name)

    def __get__(self, instance: object, owner: type | None = None) -> Self:
        return self if instance is None else replace(self, _owner=instance)

    def __str__(self) -> str:
        return self._name


type Pointer = Ref | tuple[Ref, *tuple[Key, ...]]
"""An element, or one inside it."""


def ref() -> Ref:
    """Make a `Ref`, to declare on a component or to use within one render."""
    return Ref()


__all__ = ["Pointer", "Ref", "ref"]
