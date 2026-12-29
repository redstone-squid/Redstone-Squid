"""Names for elements that a component wants to point at later."""

from collections.abc import Hashable
from dataclasses import dataclass, field, replace
from typing import Self


@dataclass(frozen=True, slots=True)
class Ref:
    """Points at whichever element was drawn with it as ``ref=``.

    Declare it on a component, attach it in render, and use it in place of the element::

        class Results(ui.Component):
            rows = ui.ref()

            def render(self):
                return ui.paginated(*(ui.paragraph(row.name, ref=self.rows[row.id]) for row in ...), key="results")

            async def _add(self, event):
                ...
                event.reveal(self.rows[new.id])

    Each instance of the component gets its own. Index it with something that identifies an
    item to point at one of many. A ref holds no results: `LayoutContext.plan` looks them up.
    """

    _token: object = field(default_factory=object, repr=False)
    _owner: object = field(default=None, repr=False)
    _name: str = ""
    _items: tuple[Hashable, ...] = ()

    def __set_name__(self, owner: type, name: str) -> None:
        object.__setattr__(self, "_name", name)

    def __get__(self, instance: object, owner: type | None = None) -> Self:
        return self if instance is None else replace(self, _owner=instance)

    def __getitem__(self, item: Hashable) -> Self:
        return replace(self, _items=(*self._items, item))

    def __str__(self) -> str:
        return (self._name or "ref") + "".join(f"[{item!r}]" for item in self._items)


def ref() -> Ref:
    """Make a `Ref`, to declare on a component or to use within one render."""
    return Ref()


__all__ = ["Ref", "ref"]
