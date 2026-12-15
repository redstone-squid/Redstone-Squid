"""Machine-resolved picker windows shared by rendering and selection transitions."""

from dataclasses import dataclass
from itertools import chain
from typing import Protocol

from squid_ui.authoring.semantic import Choice, LayoutNode
from squid_ui.factories import actions as build_actions
from squid_ui.factories import paragraph
from squid_ui.planning.pagination.cursors import content_fingerprint
from squid_ui_widgets._actions import MachineKeySegment, WindowSelection
from squid_ui_widgets.drivers import MachineControls


class _Keyed(Protocol):
    @property
    def key(self) -> str: ...


class OptionPages[ItemT: _Keyed]:
    """Reuse an immutable set of available items and its revision across page turns."""

    def __init__(self, available: tuple[ItemT, ...], per: int, *, generation: int = 0) -> None:
        self.available = available
        self.per = per
        self.revision = content_fingerprint(chain((str(per), str(generation)), (item.key for item in available)))

    def window(self, page: int) -> OptionWindow[ItemT]:
        page, pages = OptionWindow.bounds(len(self.available), page, self.per)
        start = page * self.per
        return OptionWindow(self.available[start : start + self.per], page, pages, self.revision)


@dataclass(frozen=True, slots=True)
class OptionWindow[ItemT: _Keyed = Choice]:
    """One page of available choices and the scope of its replacement submission.

    The revision covers the ordered available keys and window size. Labels may change
    without invalidating a submission; membership, availability, and order may not.
    This is a stale-input check, not authentication of a routed action.
    """

    choices: tuple[ItemT, ...]
    page: int
    pages: int
    revision: str

    @staticmethod
    def bounds(count: int, page: int, per: int) -> tuple[int, int]:
        """Clamp the page and return the page count without building a menu."""
        if per < 1 or per > 25:
            message = "option window size must be between 1 and 25"
            raise ValueError(message)
        pages = max(1, (count + per - 1) // per)
        return max(0, min(page, pages - 1)), pages

    @property
    def keys(self) -> frozenset[str]:
        return frozenset(choice.key for choice in self.choices)

    def selection_action(self, group: MachineKeySegment) -> str:
        """Identify the rendered window even if the machine later turns a page."""
        return WindowSelection(group, self.page, self.revision).encode()

    def matches(self, scope: WindowSelection) -> bool:
        return self.page == scope.page and self.revision == scope.revision

    def navigation(self, controls: MachineControls, key: str, *, previous: str, next: str) -> tuple[LayoutNode, ...]:
        """Render the resolved page's footer and driver-bound movement controls."""
        if self.pages == 1:
            return ()
        return (
            paragraph(controls.chrome.page_footer(self.page + 1, self.pages)),
            build_actions(
                controls.action(
                    controls.chrome.previous,
                    previous,
                    key=f"{key}.previous",
                    available=self.page > 0,
                ),
                controls.action(
                    controls.chrome.next,
                    next,
                    key=f"{key}.next",
                    available=self.page < self.pages - 1,
                ),
                key=f"{key}.pager",
                overflow="menu",
            ),
        )
