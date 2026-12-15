"""Ordered selections shared by menus and individual controls."""

from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType

from squid_reactivity import Reactive, state
from squid_ui.interactions import ActionEvent, ChoiceEvent, PressEvent, PressHandler
from squid_ui.interactions.choices import SelectionWindow
from squid_ui.sources import LoadedBatch

type SelectionHandler[ItemT, ContextT = object] = Callable[[ActionEvent[ContextT], tuple[ItemT, ...]], Awaitable[None]]


class Selection[ItemT, ContextT = object](Reactive):
    """Keep ordered picks while the available items change.

    Picks can start below the minimum and accumulate across pages. Once
    selected, removal stops at the minimum. Set retain=False for commands
    where each submission stands alone, such as picking a sort order.
    """

    _picked: Mapping[str, ItemT] = state(opaque=True)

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
        self._picked = self._index(picked)
        if len(self._picked) > maximum or (self._picked and not retain):
            msg = "initial picks require a retained selection with enough capacity"
            raise ValueError(msg)

    def _index(self, items: Iterable[ItemT] | LoadedBatch[ItemT]) -> Mapping[str, ItemT]:
        pairs = (
            zip(items.keys, items.batch.items, strict=True)
            if isinstance(items, LoadedBatch)
            else ((self.identity(item), item) for item in items)
        )
        indexed: dict[str, ItemT] = {}
        for key, item in pairs:
            if not key or key in indexed:
                msg = "selection identities must be nonempty and unique"
                raise ValueError(msg)
            indexed[key] = item
        return MappingProxyType(indexed)

    @property
    def picked(self) -> tuple[ItemT, ...]:
        return tuple(self._picked.values())

    @property
    def keys(self) -> tuple[str, ...]:
        return tuple(self._picked)

    @property
    def _floor(self) -> int:
        """A retained selection may build up to the minimum one item at a time."""
        return min(len(self._picked), self.minimum) if self.retain else self.minimum

    def controls(
        self, visible: Iterable[ItemT] | LoadedBatch[ItemT], *, revision: Callable[[], object] | None = None
    ) -> SelectionControls[ItemT, ContextT]:
        """Bind one window. For dynamic sources, supply the current revision.

        Pass a batch loaded with the same identity function to reuse its keys.
        Change the revision when the query, identities or order changes.
        """
        items = self._index(visible)
        return SelectionControls(
            self, items, SelectionWindow(frozenset(items)), revision, revision() if revision else None
        )

    async def _publish(self, event: ActionEvent[ContextT], keys: tuple[str, ...], visible: Mapping[str, ItemT]) -> None:
        if not self._floor <= len(keys) <= self.maximum:
            return
        previous = self._picked
        if self.retain and keys == tuple(previous):
            return
        # A new page may include a fresh copy of an existing pick. Keep the
        # item the user picked until they remove or replace it.
        items = {key: previous[key] if key in previous else visible[key] for key in keys}
        if self.retain:
            self._picked = MappingProxyType(items)
        if self.on_change is not None:
            await self.on_change(event, tuple(items.values()))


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
        return tuple(key for key in self.selection._picked if key in self.visible)

    @property
    def bounds(self) -> tuple[int, int]:
        """Visible minimum and maximum. At zero capacity omit the menu."""
        selection = self.selection
        keys = () if selection.maximum == 1 else selection._picked
        minimum, maximum = self._window.bounds(keys, selection._floor, selection.maximum)
        return (minimum, maximum) if minimum <= maximum else (0, 0)

    @property
    def current(self) -> bool:
        return self._revision is None or self._revision() == self._displayed

    async def change(self, event: ChoiceEvent[ContextT]) -> None:
        """Replace only the displayed picks. A single pick replaces globally."""
        if not self.current:
            return
        previous = () if self.selection.maximum == 1 and event.selected else self.selection.keys
        merged = self._window.replace(previous, event.selected)
        if merged is not None:
            await self.selection._publish(event, merged, self.visible)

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
        if self.selection.maximum == 1:
            await self.selection._publish(event, keys, self.visible)
        else:
            previous = self.selection._picked
            await self.selection._publish(
                event, (*previous, *(key for key in keys if key not in previous)), self.visible
            )

    def remove(self, key: str) -> PressHandler[ContextT]:
        """Remove a retained pick even if it is outside this window."""

        async def remove(event: ActionEvent[ContextT]) -> None:
            picked = self.selection._picked
            if self.current and key in picked:
                await self.selection._publish(event, tuple(old for old in picked if old != key), self.visible)

        return remove

    def toggle(self, key: str) -> PressHandler[ContextT]:
        """Toggle one visible key, checking the current selection on press."""

        async def toggle(event: PressEvent[ContextT]) -> None:
            if key not in self.visible:
                return
            if key in self.selection._picked:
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
            picked = self.selection._picked
            if new not in self.visible or new in picked or key not in picked:
                return
            await self.selection._publish(event, tuple(new if old == key else old for old in picked), self.visible)

        return swap


__all__ = ["Selection", "SelectionControls", "SelectionHandler"]
