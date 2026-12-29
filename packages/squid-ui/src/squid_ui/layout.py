"""Scoped layout facts, with explicit unknown answers for incomplete content."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from enum import StrEnum
from itertools import count
from typing import TYPE_CHECKING, Any, Never, Protocol

from squid_ui.content.text import NEUTRAL, Localization
from squid_ui.errors import LayoutError
from squid_ui.paths import ROOT, ComponentPath, Path, path_text
from squid_ui.refs import Pointer

if TYPE_CHECKING:
    from squid_ui.authoring.presentations import FidelityEffect, SemanticRef
    from squid_ui.planning.composition import OccurrenceId
    from squid_ui.planning.pagination.navigation import NavigationContext
    from squid_ui.selectors import Match, Query, Selector


# Components may request a destination before they are mounted. Stamp commands at
# invocation so transaction commit and asynchronous fetches cannot reorder them.
navigation_sequence = count(1)


class UnknownReason(StrEnum):
    UNLOADED = "unloaded"
    UNSUPPORTED = "unsupported"
    INCOMPLETE = "incomplete"


@dataclass(frozen=True, slots=True)
class Known[T]:
    value: T

    def require(self) -> T:
        return self.value


@dataclass(frozen=True, slots=True)
class Unknown:
    reason: UnknownReason
    detail: str

    def require(self) -> Never:
        raise FactUnavailableError(self)


type Fact[T] = Known[T] | Unknown


class FactUnavailableError(LayoutError):
    """A required contextual read could not be established in its captured scope."""

    def __init__(self, fact: Unknown) -> None:
        self.fact = fact
        super().__init__(f"{fact.reason}: {fact.detail}")


@dataclass(frozen=True, slots=True)
class RegionRef:
    keys: Path


@dataclass(frozen=True, slots=True)
class ElementRef[T]:
    """A loaded row, named by its type and key because the source outlives the component that drew it."""

    kind: type[T]
    key: str


@dataclass(frozen=True, slots=True)
class PageCoordinate:
    region: OccurrenceId
    index: Fact[int]

    @property
    def number(self) -> Fact[int]:
        return Known(self.index.value + 1) if isinstance(self.index, Known) else self.index


@dataclass(frozen=True, slots=True)
class RegionFacts:
    identity: OccurrenceId
    _count: Fact[int]
    _selection: Fact[PageCoordinate | None]
    _groups: Fact[int]
    _navigation: NavigationContext | None = field(default=None, kw_only=True)
    _observe: Callable[[str, object], None] | None = field(default=None, compare=False, repr=False)

    def _read[T](self, name: str, value: T) -> T:
        if self._observe is not None:
            self._observe(name, value)
        return value

    @property
    def page_count(self) -> Fact[int]:
        """Rendered page total, when established for this capture."""
        return self._read("count", self._count)

    @property
    def selection(self) -> Fact[PageCoordinate | None]:
        return self._read("selection", self._selection)

    @property
    def navigation(self) -> NavigationContext | None:
        """Available movements and their bindings for this captured selection."""
        return self._read("navigation", self._navigation)

    @property
    def group_count(self) -> Fact[int]:
        """Authored group count, independent of the evidence that those groups fit."""
        return self._read("groups", self._groups)


class ScopeQuery(Protocol):
    def __call__[T](self, selector: Selector[T]) -> Query[T]: ...


type ElementTarget = Pointer | Match[Any]

type Observe = Callable[[str, object], None]


@dataclass(frozen=True, slots=True)
class PlannedElement:
    """What the planner decided about one authored element.

    Everything except `shown` and `pages` describes the whole document, so it is the same
    whichever page is open.
    """

    keys: Path
    _shown: bool = False
    _visible: bool = False
    _form: int | str = 0
    _shortened: bool = False
    _effects: tuple[FidelityEffect, ...] = ()
    _pages: Fact[tuple[int, ...]] = Known(())
    _region: RegionFacts | None = None
    _here: bool = field(default=False, kw_only=True)
    _observe: Observe | None = field(default=None, compare=False, repr=False, kw_only=True)

    def _read[T](self, name: str, value: T) -> T:
        if self._observe is not None:
            self._observe(name, value)
        return value

    @property
    def shown(self) -> bool:
        """Whether any of it is in the message, on any page. From `Plan.page`, on the open page."""
        return self._read("visibility", self._visible) if self._here else self._read("shown", self._shown)

    @property
    def form(self) -> int | str:
        """The version in use: 0 for the full one, 1 for its first fallback, or an alternative's key."""
        return self._read("form", self._form)

    @property
    def shortened(self) -> bool:
        """Whether any of it was cut, dropped, or replaced with a fallback."""
        return self._read("shortened", self._shortened)

    @property
    def effects(self) -> tuple[FidelityEffect, ...]:
        """Each change to it, or to something it contains or is part of."""
        return self._read("effects", self._effects)

    @property
    def pages(self) -> Fact[tuple[int, ...]]:
        """The numbers of the pages it is on, in the innermost pager around it.

        Outside a pager this is page 1. It is unknown when only the open page was planned.
        """
        return self._read("pages", self._pages)

    @property
    def region(self) -> RegionFacts:
        """Its own pager. Raises `FactUnavailableError` if it has none."""
        if self._region is None:
            detail = f"{path_text(self.keys)} is not a pager in this layout"
            raise FactUnavailableError(Unknown(UnknownReason.INCOMPLETE, detail))
        return replace(self._region, _observe=self._observe)


class ElementLookup(Protocol):
    def __call__(self, target: ElementTarget | SemanticRef) -> PlannedElement | None: ...


@dataclass(frozen=True, slots=True)
class PagePlan:
    """The planner's decisions, with `PlannedElement.shown` answered for the open page only."""

    _find: Callable[[ElementTarget], PlannedElement]

    def __getitem__(self, target: ElementTarget) -> PlannedElement:
        return replace(self._find(target), _here=True)


@dataclass(frozen=True, slots=True)
class Plan:
    """The planner's decisions about each element of the document.

    ``plan[self.choices]`` finds the element drawn with ``ref=self.choices``, and
    ``plan[self.choices, key]`` the item with that key inside it. A match from a query also works.
    """

    _find: Callable[[ElementTarget], PlannedElement]

    def __getitem__(self, target: ElementTarget) -> PlannedElement:
        return self._find(target)

    @property
    def page(self) -> PagePlan:
        """The same lookup for the page that is open.

        Content that depends on this can differ in height between pages, so how much each page
        holds can too. A page still starts where the one before it ended.
        """
        return PagePlan(self._find)


@dataclass(frozen=True, slots=True)
class DocumentScope:
    _query: ScopeQuery
    _size: int = 0

    def query[T](self, selector: Selector[T]) -> Query[T]:
        return self._query(selector)


@dataclass(frozen=True, slots=True)
class _ObservedScope:
    reader: ScopeQuery
    observations: list[tuple[object, object]]
    name: str
    consume: Callable[[int], None] | None
    size: int

    def __call__[T](self, selector: Selector[T]) -> Query[T]:
        result = self.reader(selector)
        matches = result.all()
        if self.consume is not None:
            self.consume(1 + self.size)
        self.observations.append((("query", self.name, selector.description), tuple((m.path, m.node) for m in matches)))
        return result


def partial_lookup(find: ElementLookup) -> ElementLookup:
    """Leave out what planning only the open page cannot establish."""
    unknown = Unknown(UnknownReason.INCOMPLETE, "other pages have not been planned")

    def lookup(target: ElementTarget | SemanticRef) -> PlannedElement | None:
        found = find(target)
        if found is None:
            return None
        region = replace(found._region, _count=unknown) if found._region is not None else None
        return replace(found, _pages=unknown, _region=region)

    return lookup


class LayoutContext:
    """One contextual occurrence's immutable candidate facts and recorded reads."""

    def __init__(
        self,
        *,
        authored: DocumentScope,
        placed: DocumentScope,
        visible: DocumentScope,
        regions: Mapping[RegionRef, RegionFacts],
        find: ElementLookup,
        containing: OccurrenceId | None = None,
        capabilities: frozenset[str] = frozenset(),
        localization: Localization = NEUTRAL,
        invocations: tuple[tuple[str, OccurrenceId | None, bool], ...] = (),
    ) -> None:
        self._invocations = invocations
        self.capabilities = capabilities
        self.localization = localization
        self.observations: list[tuple[object, object]] = []
        self._scopes = (authored, placed, visible)
        self._consume: Callable[[int], None] | None = None
        self.authored = DocumentScope(
            _ObservedScope(authored._query, self.observations, "authored", None, authored._size), authored._size
        )
        self.placed = DocumentScope(
            _ObservedScope(placed._query, self.observations, "placed", None, placed._size), placed._size
        )
        self.visible = DocumentScope(
            _ObservedScope(visible._query, self.observations, "visible", None, visible._size), visible._size
        )
        self._regions = regions
        self._find = find
        self._containing = containing
        self._owner = ROOT

    def _evaluating(
        self,
        consume: Callable[[int], None] | None,
        *,
        owner: ComponentPath = ROOT,
        containing: OccurrenceId | None = None,
        partial: bool = False,
        authored: DocumentScope | None = None,
    ) -> LayoutContext:
        regions = self._regions
        if partial:
            unknown = Unknown(UnknownReason.INCOMPLETE, "other contextual views have not been resolved")
            regions = {ref: replace(facts, _count=unknown) for ref, facts in regions.items()}
        result = LayoutContext(
            authored=authored or self._scopes[0],
            placed=self._scopes[2] if partial else self._scopes[1],
            visible=self._scopes[2],
            regions=regions,
            find=partial_lookup(self._find) if partial else self._find,
            containing=containing,
            capabilities=self.capabilities,
            localization=self.localization,
            invocations=self._invocations,
        )
        result._consume = consume
        result._owner = owner
        scopes = result._scopes
        result.authored, result.placed, result.visible = tuple(
            DocumentScope(_ObservedScope(scope._query, result.observations, name, consume, scope._size), scope._size)
            for scope, name in zip(scopes, ("authored", "placed", "visible"), strict=True)
        )
        return result

    @property
    def view_dependent(self) -> bool:
        for key, _value in self.observations:
            match key:
                case ("query", "visible", _) | (*_, "selection" | "visibility" | "navigation"):
                    return True
        return False

    @property
    def plan(self) -> Plan:
        """The planner's decisions about each element, such as whether it was shortened."""
        return Plan(self._element)

    def _element(self, target: ElementTarget) -> PlannedElement:
        if self._consume is not None:
            self._consume(1)
        found = self._find(target)
        if found is None:
            match target:
                case Match():
                    message = f"{target.path!r} is not in this layout"
                case (ref, *keys):
                    message = f"nothing was drawn at {ref}[{', '.join(map(repr, keys))}]"
                case _:
                    message = f"no element was drawn with ref={target}"
            raise LayoutError(message)
        return replace(found, _observe=self._recorder(found.keys))

    def _recorder(self, keys: Path) -> Observe:
        """Record what the content read about an element, to replan when an answer changes."""
        return lambda name, answer: self.observations.append(((keys, name), answer))

    def region(self) -> RegionFacts:
        """The pager around this content."""
        if self._consume is not None:
            self._consume(1 + len(self._regions))
        for reference, facts in self._regions.items():
            if facts.identity == self._containing:
                return replace(facts, _observe=self._recorder(reference.keys))
        raise FactUnavailableError(Unknown(UnknownReason.INCOMPLETE, "this content is not in a pager"))
