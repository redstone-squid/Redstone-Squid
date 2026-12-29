"""Names for elements that a component wants to point at later."""

from dataclasses import dataclass, field, replace
from typing import Self


@dataclass(frozen=True, slots=True)
class Ref:
    """Points at the element drawn with it as ``ref=``.

    Declare it on a component, attach it in render, and use it in place of the element.
    A key after it finds one item inside that element::

        class Results(ui.Component):
            rows = ui.ref()

            def render(self):
                return ui.paginated(*(ui.paragraph(row.name, key=row.id) for row in ...), key="rows", ref=self.rows)

            async def _add(self, event):
                ...
                event.reveal(self.rows, new.id)

    Each instance of the component gets its own. A ref holds no results: `LayoutContext.plan`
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


type Pointer = Ref | tuple[Ref, str]
"""An element, or the item with a key inside it."""


def ref() -> Ref:
    """Make a `Ref`, to declare on a component or to use within one render."""
    return Ref()


__all__ = ["Pointer", "Ref", "ref"]
