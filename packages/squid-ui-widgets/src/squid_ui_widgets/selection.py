"""Ordered selections shared by menus and individual controls."""

from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType

from squid_reactivity import Reactive, state
from squid_ui.interactions import ActionEvent, ChoiceEvent, PressEvent, PressHandler
from squid_ui.interactions.choices import SelectionWindow

type SelectionHandler[ItemT, ContextT = object] = Callable[[ActionEvent[ContextT], tuple[ItemT, ...]], Awaitable[None]]


class Selection[ItemT, ContextT = object](Reactive):
    """Keep ordered picks while the available items change.

    Picks can start below the minimum and accumulate across pages. Once
    selected, removal stops at the minimum. Set retain=False for commands
    where each submission stands alone, such as picking a sort order.
    """

    _picked: tuple[ItemT, ...] = state(())

    def __init__(
        self,
        *,
        identity: Callable[[ItemT], str],
        picked: Iterable[ItemT] = (),
        minimum: int = 0,
        maximum: int = 1,
        on_change: SelectionHandler[ItemT, ContextT] | None = None,
        retain: bool = True,
    ) -> None:
        if not 0 <= minimum <= maximum or maximum < 1:
            msg = "selection bounds must satisfy 0 <= minimum <= maximum and maximum >= 1"
            raise ValueError(msg)
        self.identity = identity
        self.minimum = minimum
        self.maximum = maximum
        self.retain = retain
        self.on_change = on_change
        self._picked = tuple(self._index(picked).values())
        if len(self._picked) > maximum or (self._picked and not retain):
            msg = "initial picks require a retained selection with enough capacity"
            raise ValueError(msg)

    def _index(self, items: Iterable[ItemT]) -> dict[str, ItemT]:
        indexed: dict[str, ItemT] = {}
        for item in items:
            key = self.identity(item)
            if not key or key in indexed:
                msg = "selection identities must be nonempty and unique"
                raise ValueError(msg)
            indexed[key] = item
        return indexed

    @property
    def picked(self) -> tuple[ItemT, ...]:
        return self._picked

    @property
    def keys(self) -> tuple[str, ...]:
        return tuple(map(self.identity, self._picked))

    @property
    def _floor(self) -> int:
        """A retained selection may build up to the minimum one item at a time."""
        return min(len(self._picked), self.minimum) if self.retain else self.minimum

    def controls(
        self, visible: Iterable[ItemT], *, revision: Callable[[], object] | None = None
    ) -> SelectionControls[ItemT, ContextT]:
        """Bind one window. For dynamic sources, supply the current revision.

        Change the revision when the query, available identities or order
        changes. A page turn alone can leave it unchanged.
        """
        items = self._index(visible)
        return SelectionControls(
            self, MappingProxyType(items), SelectionWindow(frozenset(items)), revision, revision() if revision else None
        )

    async def _publish(self, event: ActionEvent[ContextT], updated: tuple[ItemT, ...]) -> None:
        if not self._floor <= len(updated) <= self.maximum:
            return
        if self.retain:
            if tuple(map(self.identity, updated)) == self.keys:
                return
            self._picked = updated
        if self.on_change is not None:
            await self.on_change(event, updated)


@dataclass(frozen=True, slots=True)
class SelectionControls[ItemT, ContextT = object]:
    """Bind the same selection to a menu, a grid of toggles or a list of removals."""

    selection: Selection[ItemT, ContextT]
    visible: Mapping[str, ItemT]
    _window: SelectionWindow
    _revision: Callable[[], object] | None
    _displayed: object

    @property
    def selected(self) -> tuple[str, ...]:
        """Selected keys in this window, for a controlled menu."""
        return tuple(key for key in self.selection.keys if key in self.visible)

    @property
    def bounds(self) -> tuple[int, int]:
        """Visible minimum and maximum. At zero capacity omit the menu."""
        selection = self.selection
        keys = () if selection.maximum == 1 else selection.keys
        minimum, maximum = self._window.bounds(keys, selection._floor, selection.maximum)
        return (minimum, maximum) if minimum <= maximum else (0, 0)

    @property
    def current(self) -> bool:
        return self._revision is None or self._revision() == self._displayed

    async def change(self, event: ChoiceEvent[ContextT]) -> None:
        """Replace only the displayed picks. A single pick replaces globally."""
        selection = self.selection
        minimum, maximum = self.bounds
        if not self.current or not minimum <= len(event.selected) <= maximum:
            return
        previous = selection.keys
        if selection.maximum == 1 and event.selected:
            previous = ()
        merged = self._window.replace(previous, event.selected)
        if merged is None:
            return
        items = {**self.visible, **dict(zip(selection.keys, selection.picked, strict=True))}
        await selection._publish(event, tuple(items[key] for key in merged))

    async def add(self, event: ChoiceEvent[ContextT]) -> None:
        """Accumulate results from a menu without preselected options."""
        await self._add(event, event.selected)

    async def _add(self, event: ActionEvent[ContextT], keys: tuple[str, ...]) -> None:
        if (
            not self.current
            or not keys
            or len(keys) > self.selection.maximum
            or len(set(keys)) != len(keys)
            or not self._window.visible.issuperset(keys)
        ):
            return
        selection = self.selection
        previous = () if selection.maximum == 1 else selection.picked
        picked = set(map(selection.identity, previous))
        await selection._publish(event, (*previous, *(self.visible[key] for key in keys if key not in picked)))

    def remove(self, key: str) -> PressHandler[ContextT]:
        """Remove a retained pick even if it is outside this window."""

        async def remove(event: ActionEvent[ContextT]) -> None:
            if self.current and key in self.selection.keys:
                items = tuple(item for item in self.selection.picked if self.selection.identity(item) != key)
                await self.selection._publish(event, items)

        return remove

    def toggle(self, key: str) -> PressHandler[ContextT]:
        """Toggle one visible key, checking the current selection on press."""

        async def toggle(event: PressEvent[ContextT]) -> None:
            if key not in self.visible:
                return
            if key in self.selection.keys:
                await self.remove(key)(event)
            else:
                await self._add(event, (key,))

        return toggle

    def replace(self, key: str) -> Callable[[ChoiceEvent[ContextT]], Awaitable[None]]:
        """Swap a retained pick in place, publishing only the complete new tuple."""

        async def swap(event: ChoiceEvent[ContextT]) -> None:
            if not self.current or len(event.selected) != 1:
                return
            new = event.selected[0]
            picked = self.selection.keys
            if new not in self.visible or new in picked or key not in picked:
                return
            items = self.selection.picked
            index = picked.index(key)
            await self.selection._publish(event, (*items[:index], self.visible[new], *items[index + 1 :]))

        return swap


__all__ = ["Selection", "SelectionControls", "SelectionHandler"]
