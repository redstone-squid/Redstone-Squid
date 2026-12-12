"""Declare how a node may adapt when its content does not fit a target.

Each wrapper grants the planner one permission or constraint over the node it wraps,
such as shortening prose or keeping a region on one page. Framework nodes build them
with the `Adaptable` methods, for example ``sl.paragraph(text).truncate()``.

Permission to lose text (`truncate`, `spill`, `best_effort`) reaches every descendant, and the
nearest one wins. `intact` withdraws it for a subtree, such as a warning inside a best-effort
section.
"""

from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import Field as DataclassField
from dataclasses import dataclass, field
from enum import IntEnum
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, ClassVar, Literal

from squid_ui.content.text import TextLike
from squid_ui.pages import FIRST_PAGE, InitialPage, PageEvent, PageOwnership, RoutedPage, page_owner
from squid_ui.target_types import Axis, Renderable, RenderTarget, Structure

if TYPE_CHECKING:
    from squid_ui.layout import LayoutContext
    from squid_ui.planning.pagination.navigation import NavFactory


class Importance(IntEnum):
    LOW = -100
    NORMAL = 0
    HIGH = 100


class Adaptable[RenderTargetT = RenderTarget, ContextT = object](Renderable[RenderTargetT, ContextT]):
    """A framework node that can declare how it may adapt when content does not fit.

    Each method wraps the node in one adaptation node. Chained calls apply in reading order:
    ``sl.paragraph(text).truncate().budget(min=100, prefer=350)`` budgets the truncated node.
    A custom ``Renderable`` does not inherit these, so the names stay free for its own fields.
    """

    __slots__ = ()

    def truncate(self, *, keep: Literal["head", "tail"] = "head") -> Truncated[RenderTargetT, ContextT]:
        """Allow prose in this node to truncate when no lossless plan fits."""
        return Truncated(self, keep)

    def spill(self) -> Spilled[RenderTargetT, ContextT]:
        """Allow a static collection in this node to omit its lowest-priority entries."""
        return Spilled(self)

    def intact(self) -> Intact[RenderTargetT, ContextT]:
        """Keep this node's text whole even when an ancestor allows shortening or spilling it."""
        return Intact(self)

    def optional(self, *, importance: Importance = Importance.LOW) -> OptionalContent[RenderTargetT, ContextT]:
        """Allow the whole node to disappear as an explicit last resort."""
        return OptionalContent(self, importance)

    def best_effort(self) -> BestEffort[RenderTargetT, ContextT]:
        """Allow safe prose truncation and static collection spill, never consequential loss."""
        return BestEffort(self)

    def budget(
        self, *, min: int = 0, prefer: int | None = None, stretch: int = 0, limits: Mapping[Axis, int] | None = None
    ) -> Budgeted[RenderTargetT, ContextT]:
        """Reserve and cap the resources this node may use.

        ``min``, ``prefer`` and ``stretch`` budget its text: a hard floor, a preferred size, and
        a lossless stretch band. ``limits`` caps other resources, such as attachments.
        """
        if prefer is None:
            if min or stretch:
                message = "a character budget needs prefer"
                raise ValueError(message)
            return Budgeted(self, limits=limits or {})
        return Budgeted(self, CharacterBudget(min, prefer, stretch), limits=limits or {})

    def unbreakable(self) -> Unbreakable[RenderTargetT, ContextT]:
        """Keep this node atomic when its containing region paginates."""
        return Unbreakable(self)

    def keep_with_next(self) -> KeepWithNext[RenderTargetT, ContextT]:
        """Keep this node off the bottom of a region page without its successor."""
        return KeepWithNext(self)

    def paged(
        self,
        *,
        key: str,
        chars: int | None = None,
        min: int = 0,
        stretch: int = 0,
        min_fill: int = 0,
        widows: int = 1,
        page_size: int | None = None,
        page: int | InitialPage | RoutedPage = 0,
        on_change: Callable[[PageEvent], Awaitable[None]] | None = None,
        footer: Callable[[LayoutContext], TextLike] | None = None,
        controls: NavFactory | None = None,
    ) -> Paged[RenderTargetT, ContextT] | Budgeted[RenderTargetT, ContextT]:
        """Split this node into pages keyed by ``key``.

        Pages fill the space the message has left, or about ``chars`` characters each.
        ``min`` and ``stretch`` budget a ``chars`` page against its neighbours.
        ``page_size`` puts that many units, such as `Lines` entries, on each page even
        when more would fit. ``page`` is where it opens; ``-1`` opens on the last page.
        With ``on_change`` the application keeps the page.
        """
        paged = Paged(self, key, chars, min_fill, widows, page_owner(page, on_change), footer, page_size, controls)
        if chars is None:
            if min or stretch:
                message = "paged() needs chars to budget min or stretch"
                raise ValueError(message)
            return paged
        return Budgeted(paged, CharacterBudget(min, chars, stretch))


class Wrapper[RenderTargetT = RenderTarget, ContextT = object](Renderable[RenderTargetT, ContextT]):
    """A node that wraps exactly one ``node`` with a layout constraint or permission."""

    __slots__ = ()
    __dataclass_fields__: ClassVar[dict[str, DataclassField[Any]]]
    STRUCTURE: ClassVar[Structure] = Structure(layout=("node",))

    if TYPE_CHECKING:

        @property
        def node(self) -> Renderable[RenderTargetT, ContextT]: ...


@dataclass(frozen=True, slots=True)
class Truncated[RenderTargetT = RenderTarget, ContextT = object](
    Wrapper[RenderTargetT, ContextT], Adaptable[RenderTargetT, ContextT]
):
    node: Renderable[RenderTargetT, ContextT]
    keep: Literal["head", "tail"] = "head"


@dataclass(frozen=True, slots=True)
class Spilled[RenderTargetT = RenderTarget, ContextT = object](
    Wrapper[RenderTargetT, ContextT], Adaptable[RenderTargetT, ContextT]
):
    node: Renderable[RenderTargetT, ContextT]


@dataclass(frozen=True, slots=True)
class Intact[RenderTargetT = RenderTarget, ContextT = object](
    Wrapper[RenderTargetT, ContextT], Adaptable[RenderTargetT, ContextT]
):
    node: Renderable[RenderTargetT, ContextT]


def text_loss_permission(ancestors: Iterable[object]) -> Truncated | Spilled | BestEffort | None:
    """The nearest ancestor that lets text be shortened or spilled, given ancestors nearest first.

    None when no ancestor grants it, or when an `Intact` comes first.
    """
    for ancestor in ancestors:
        if isinstance(ancestor, Truncated | Spilled | BestEffort):
            return ancestor
        if isinstance(ancestor, Intact):
            return None
    return None


@dataclass(frozen=True, slots=True)
class OptionalContent[RenderTargetT = RenderTarget, ContextT = object](
    Wrapper[RenderTargetT, ContextT], Adaptable[RenderTargetT, ContextT]
):
    node: Renderable[RenderTargetT, ContextT]
    importance: Importance = Importance.LOW


@dataclass(frozen=True, slots=True)
class BestEffort[RenderTargetT = RenderTarget, ContextT = object](
    Wrapper[RenderTargetT, ContextT], Adaptable[RenderTargetT, ContextT]
):
    node: Renderable[RenderTargetT, ContextT]


@dataclass(frozen=True, slots=True)
class CharacterBudget:
    """A text grant: a hard floor, a preferred size, and a lossless stretch band."""

    minimum: int
    preferred: int
    stretch: int = 0

    def __post_init__(self) -> None:
        if self.minimum < 0 or self.preferred < 0 or self.stretch < 0:
            message = "layout budgets must not be negative"
            raise ValueError(message)
        if self.minimum > self.preferred:
            message = "layout budget min must not exceed prefer"
            raise ValueError(message)

    @property
    def ceiling(self) -> int:
        """The most text the region may hold."""
        return self.preferred + self.stretch


@dataclass(frozen=True, slots=True)
class Budgeted[RenderTargetT = RenderTarget, ContextT = object](
    Wrapper[RenderTargetT, ContextT], Adaptable[RenderTargetT, ContextT]
):
    """Reserve and cap the resources of one logical region.

    Limits use the target's counting rules for each axis. They never relax platform
    capacities or authorize content loss, and a target that cannot count an axis rejects
    the candidate. Text is budgeted only through ``characters``.
    """

    node: Renderable[RenderTargetT, ContextT]
    characters: CharacterBudget | None = None
    limits: Mapping[Axis, int] = field(default_factory=dict, kw_only=True)

    def __post_init__(self) -> None:
        if self.characters is None and not self.limits:
            message = "a budget needs a character budget or resource limits"
            raise ValueError(message)
        if Axis.DISPLAY_TEXT in self.limits:
            message = "budget text with min, prefer and stretch, not limits"
            raise ValueError(message)
        if any(value < 0 for value in self.limits.values()):
            message = "resource limits must not be negative"
            raise ValueError(message)
        object.__setattr__(self, "limits", MappingProxyType(dict(self.limits)))


@dataclass(frozen=True, slots=True)
class Unbreakable[RenderTargetT = RenderTarget, ContextT = object](
    Wrapper[RenderTargetT, ContextT], Adaptable[RenderTargetT, ContextT]
):
    """Keep every primitive produced by ``node`` together on a region page."""

    node: Renderable[RenderTargetT, ContextT]


@dataclass(frozen=True, slots=True)
class KeepWithNext[RenderTargetT = RenderTarget, ContextT = object](
    Wrapper[RenderTargetT, ContextT], Adaptable[RenderTargetT, ContextT]
):
    """Forbid a region page break immediately after ``node``."""

    node: Renderable[RenderTargetT, ContextT]


@dataclass(frozen=True, slots=True)
class Paged[RenderTargetT = RenderTarget, ContextT = object](
    Wrapper[RenderTargetT, ContextT], Adaptable[RenderTargetT, ContextT]
):
    """Paginate a keyed region's children, resolving `page` after measuring their sizes.

    Without ``chars``, a page takes whatever space the message has left.
    """

    node: Renderable[RenderTargetT, ContextT]
    key: str
    chars: int | None
    min_fill: int = 0
    widows: int = 1
    page: PageOwnership = FIRST_PAGE
    footer: Callable[[LayoutContext], TextLike] | None = None
    page_size: int | None = None
    controls: NavFactory | None = None

    def __post_init__(self) -> None:
        if not self.key:
            message = "paged region key must not be empty"
            raise ValueError(message)
        if self.page_size is not None and self.page_size < 1:
            message = "paged region page_size must be positive"
            raise ValueError(message)
        if self.chars is not None and self.chars < 1:
            message = "paged region chars must be positive"
            raise ValueError(message)
        if self.min_fill < 0:
            message = "paged region min_fill must not be negative"
            raise ValueError(message)
        if self.widows < 1:
            message = "paged region widows must be at least 1"
            raise ValueError(message)


__all__ = [
    "Adaptable",
    "BestEffort",
    "Budgeted",
    "CharacterBudget",
    "Importance",
    "Intact",
    "KeepWithNext",
    "OptionalContent",
    "Paged",
    "Spilled",
    "Truncated",
    "Unbreakable",
    "Wrapper",
    "text_loss_permission",
]
