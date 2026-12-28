"""One Back for every drill-down on a screen, kept separately for each tab.

A screen creates a `Navigation`, provides it with `ui.provide(widgets.navigation.current, nav)`,
and places `nav.back_action()` last in its final row. A `Browser` below it records a
step when it opens an item and leaves Back to the screen. Without a provided
`Navigation`, each `Browser` keeps its own Back.

Steps opened inside a tab or a detail belong to it. Switching tabs hides them and
returning shows them again, so the reader comes back to the same place. Opening
another item, or closing one, discards the steps nested inside it.
"""

from collections.abc import Callable
from dataclasses import dataclass

import squid_ui as ui
from squid_reactivity import Reactive, state
from squid_ui.authoring.semantic import Action
from squid_ui.content.text import TextLike
from squid_ui.interactions import ActionEvent
from squid_ui.planning.pagination.navigation import NAVIGATION_MODE


@dataclass(frozen=True, slots=True, eq=False)
class Selection:
    """A tab or opened item that contains a step, by its owner and key."""

    owner: object
    key: str
    selected: Callable[[], str | None]

    @property
    def shown(self) -> bool:
        return self.selected() == self.key


type Scope = tuple[Selection, ...]

scope = ui.ContextKey[Scope]("navigation-scope")
"""The selections enclosing the current render. Tabs and opened Browser items extend it."""


@dataclass(frozen=True, slots=True, eq=False)
class _Step:
    owner: object
    scope: Scope
    is_open: Callable[[], bool]
    close: Callable[[], None]

    @property
    def shown(self) -> bool:
        return self.is_open() and all(selection.shown for selection in self.scope)


class Navigation(Reactive):
    """A back stack shared by the drill-downs below the component that provides it.

    Owners must keep their instances across reloads, as a `Browser` that is updated in
    place does. A step whose owner closed it some other way is skipped.
    """

    _steps: tuple[_Step, ...] = state((), opaque=True)

    def enter(self, owner: object, *, scope: Scope, is_open: Callable[[], bool], close: Callable[[], None]) -> None:
        """Record that `owner` opened something, closing anything opened inside what it showed before."""
        self._steps = (*self._discard(owner), _Step(owner, scope, is_open, close))

    def leave(self, owner: object) -> None:
        """Forget `owner`'s step after it closed itself, closing anything opened inside it."""
        self._steps = self._discard(owner)

    @property
    def current(self) -> _Step | None:
        """The innermost step the reader can see."""
        return next((step for step in reversed(self._steps) if step.shown), None)

    async def back(self, _event: ActionEvent) -> None:
        if (step := self.current) is None:
            return
        self.leave(step.owner)
        step.close()

    def back_action(self, label: TextLike, *, key: str = "back") -> Action | None:
        """Back for the innermost visible step, or `None` when nothing is open."""
        return None if self.current is None else ui.action(label, self.back, key=key, mode=NAVIGATION_MODE)

    def _discard(self, owner: object) -> tuple[_Step, ...]:
        kept: list[_Step] = []
        for step in self._steps:
            if step.owner is owner:
                continue
            if any(selection.owner is owner for selection in step.scope):
                step.close()
                continue
            # Keep closed steps too: an item whose row went missing can reopen, and needs its Back.
            kept.append(step)
        return tuple(kept)


current = ui.ContextKey[Navigation | None]("navigation")
"""The screen's back stack, or `None` when drill-downs keep their own Back."""
