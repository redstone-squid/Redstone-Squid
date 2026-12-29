"""Describe what a UI contains before choosing how a target will display it.

Semantic nodes describe content and interaction: a Table contains rows and columns,
and Choices lets a reader select options. A target planner chooses a representation,
such as buttons or a select menu for Choices, subject to that target's limits.
The factories in squid_ui.factories are the usual way to construct these records.

Controlled and Uncontrolled specify who stores an interactive node's current value.
What may change when content does not fit is declared with the wrappers in
squid_ui.authoring.adaptations. These declarations are frozen, but referenced
application objects need not be.
"""

from collections.abc import Callable, Iterable, Iterator, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import IntEnum, StrEnum
from math import inf
from types import UnionType
from typing import TYPE_CHECKING, Any, ClassVar, Generic, Literal, TypeAliasType, TypeIs, get_args, get_origin, overload

from squid_reactivity import capture_reads
from squid_reactivity.transactions import read_only
from squid_ui.authoring.adaptations import (
    Adaptable,
    BestEffort,
    Budgeted,
    Importance,
    Intact,
    KeepWithNext,
    OptionalContent,
    Paged,
    Spilled,
    Truncated,
    Unbreakable,
)
from squid_ui.content.assets import Asset, http_url
from squid_ui.content.emoji import Emoji
from squid_ui.content.entity import ConversationType, EntityRef, EntityType
from squid_ui.content.temporal import ZonedDateTime
from squid_ui.content.text import Text, TextLike, timestamp_text
from squid_ui.errors import LayoutError, LayoutInvariantError
from squid_ui.interactions import (
    ActionMode,
    ChoiceEvent,
    EntityEvent,
    NavigateEvent,
    OpenEvent,
    PressHandler,
    ToggleEvent,
)
from squid_ui.interactions.commands import CommandPolicy
from squid_ui.interactions.forms import FormSpec, SubmitHandler
from squid_ui.interactions.guards import Guard
from squid_ui.interactions.ownership import Controlled, Ownership, Uncontrolled
from squid_ui.native import NativeNode
from squid_ui.pages import FIRST_PAGE, Continuation, PageOwnership, validate_size
from squid_ui.palette import INHERIT, Accent, Palette, Role, Tone
from squid_ui.paths import ROOT, ComponentPath, Key, Step
from squid_ui.refs import Ref
from squid_ui.routing import RouteRef
from squid_ui.target_types import ContextT as ActionContextT
from squid_ui.target_types import Renderable, RenderTarget, Structure

if TYPE_CHECKING:
    from squid_ui.layout import LayoutContext
    from squid_ui.runtime.definition import Component
    from squid_ui.runtime.histories import HistoryRecorder


class ControlOverflow(StrEnum):
    WRAP = "wrap"
    MENU = "menu"
    MENU_FIRST = "menu_first"


class NavigationDisplay(StrEnum):
    AUTO = "auto"
    INDIVIDUAL = "individual"
    GROUPED = "grouped"


class ItemDisplay(StrEnum):
    AUTO = "auto"
    OVERVIEW = "overview"
    OPENED = "opened"


class TableDisplay(StrEnum):
    AUTO = "auto"
    TABULAR = "tabular"
    RECORDS = "records"
    MATRIX = "matrix"


class MediaDisplay(StrEnum):
    AUTO = "auto"
    COLLECTION = "collection"
    FEATURED = "featured"


class Flexibility(IntEnum):
    FLEXIBLE = 0
    NORMAL = 1
    STABLE = 2


class Emphasis(StrEnum):
    SUBTLE = "subtle"
    NORMAL = "normal"
    STRONG = "strong"


class TimeStyle(StrEnum):
    SHORT_TIME = "t"
    LONG_TIME = "T"
    SHORT_DATE = "d"
    LONG_DATE = "D"
    SHORT_DATETIME = "f"
    FULL = "F"
    SHORT_NUMERIC = "s"
    LONG_NUMERIC = "S"
    RELATIVE = "R"


# --- Who owns a node's value -----------------------------------------------------------


# The application owns the value of these controls.
type ChoiceOwnership[ContextT = object] = Controlled[tuple[Key, ...], ChoiceEvent[ContextT, Any]]
type EntityOwnership[ContextT = object] = Controlled[tuple[EntityRef, ...], EntityEvent[ContextT]]
type ToggleOwnership[ContextT = object] = Controlled[bool, ToggleEvent[ContextT]]

# Layout state can also stay with the runtime when nobody needs to read it.
type ItemOwnership[ContextT = object] = Ownership[str | None, OpenEvent[str | None, ContextT]]
type DisclosureOwnership[ContextT = object] = Ownership[bool, OpenEvent[bool, ContextT]]
type NavOwnership[ContextT = object] = Ownership[str | None, NavigateEvent[ContextT]]

# The engine-managed default of each layout node, named for the state it seeds.
UNOPENED: ItemOwnership = Uncontrolled(None)
CLOSED: DisclosureOwnership = Uncontrolled(initial=False)
FIRST_OPTION: NavOwnership = Uncontrolled(None)


# --- Nodes --------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Container[RenderTargetT = RenderTarget, ContextT = object](Adaptable[RenderTargetT, ContextT]):
    """A node that arranges ``children`` without adding semantics of its own.

    Section and Article also carry a heading, and Paginated carries header and footer slots.
    """

    STRUCTURE: ClassVar[Structure] = Structure(layout=("children",))

    children: tuple[LayoutNode[RenderTargetT, ContextT], ...]


@dataclass(frozen=True, slots=True)
class Group[RenderTargetT = RenderTarget, ContextT = object](Container[RenderTargetT, ContextT]):
    key: Step | None = None
    ref: Ref | None = field(default=None, kw_only=True, repr=False)


@dataclass(frozen=True, slots=True)
class Scope[RenderTargetT = RenderTarget, ContextT = object](Group[RenderTargetT, ContextT]):
    """Content whose keys are separate from the keys around it, as a component's are."""


EVALUATING_CONTEXTUAL: ContextVar[bool] = ContextVar("squid_ui_context_evaluating", default=False)
"""Set while a Contextual callback runs, so components can refuse construction there."""


@dataclass(frozen=True, slots=True)
class Boundary[RenderTargetT = RenderTarget, ContextT = object](Adaptable[RenderTargetT, ContextT]):
    """Place a child component in the layout, where its keys are separate from its parent's.

    The runtime replaces this node with the child's rendered layout before planning.
    Component.keyed constructs it while preserving the child's target and context requirements.
    """

    component: Component[RenderTargetT, ContextT]
    key: Step

    def __post_init__(self) -> None:
        if self.key == "":
            message = "Boundary key must not be empty"
            raise ValueError(message)


@dataclass(frozen=True, slots=True)
class Contextual[RenderTargetT = RenderTarget, ContextT = object](Group[RenderTargetT, ContextT]):
    """Pure contextual content with component placements declared before planning."""

    STRUCTURE: ClassVar[Structure] = Structure(layout=("children",), nested=(("_prepared", "children"),))

    callback: Callable[[LayoutContext], DocumentLike[RenderTargetT, ContextT]] = field(kw_only=True)
    components: tuple[Boundary[RenderTargetT, ContextT], ...] = field(default=(), kw_only=True)
    _prepared: tuple[Group[RenderTargetT, ContextT], ...] = field(default=(), kw_only=True, repr=False)
    _scope: ComponentPath = field(default=ROOT, kw_only=True, repr=False)
    _identity: str = field(default="", kw_only=True, repr=False)

    def evaluate(self, context: LayoutContext) -> Document[RenderTargetT, ContextT]:
        """Run the callback for one layout attempt, rejecting reactive reads and effects."""
        token = EVALUATING_CONTEXTUAL.set(True)
        try:
            with read_only(), capture_reads() as reads:
                output = Document.of(self.callback(context))
            if reads.sources:
                message = f"context {self.key}: capture reactive inputs in render before defining the callback"
                raise LayoutError(message)
            return output
        finally:
            EVALUATING_CONTEXTUAL.reset(token)


@dataclass(frozen=True, slots=True)
class ComponentPlacement[RenderTargetT = RenderTarget, ContextT = object](Group[RenderTargetT, ContextT]):
    """A component boundary retained for source queries and delivered visibility."""

    placement: ComponentPath = field(default=ROOT, kw_only=True)


@dataclass(frozen=True, slots=True)
class PreparedSlot[RenderTargetT = RenderTarget, ContextT = object](ComponentPlacement[RenderTargetT, ContextT]):
    """A component declared with `ui.contextual`, already rendered, in the place its content chose."""


@dataclass(frozen=True, slots=True)
class Stack[RenderTargetT = RenderTarget, ContextT = object](Container[RenderTargetT, ContextT]):
    key: Key | None = None
    ref: Ref | None = field(default=None, kw_only=True, repr=False)


@dataclass(frozen=True, slots=True)
class Cluster[RenderTargetT = RenderTarget, ContextT = object](Container[RenderTargetT, ContextT]):
    key: Key | None = None
    ref: Ref | None = field(default=None, kw_only=True, repr=False)


@dataclass(frozen=True, slots=True)
class Themed[RenderTargetT = RenderTarget, ContextT = object](Container[RenderTargetT, ContextT]):
    """A subtree planned with a presentation palette override."""

    palette: Palette


@dataclass(frozen=True)
class _SectionHeading:
    # Section and Article place the heading before the inherited children. Their
    # slotted dataclasses allocate the storage for this field.
    __slots__ = ()
    heading: Heading | None


@dataclass(frozen=True, slots=True)
class Section[RenderTargetT = RenderTarget, ContextT = object](Container[RenderTargetT, ContextT], _SectionHeading):
    """A titled block of related content.

    ``accent`` accepts a `Tone`, custom `Role`, or `AccentRole.BRAND`, resolved through the active palette.
    Omit it to use `Palette.brand`, pass ``None`` for no accent, or pass an exact colour
    when the value is data, such as a guild's configured colour.

    ``thumbnail`` is a lead image shown beside the required heading.

    When the section continues onto another page, the heading opens and ``footer`` closes
    every part, so controls such as a join button stay beside the content they act on.
    """

    STRUCTURE: ClassVar[Structure] = Structure(layout=("children", "footer"), query=("heading", "children", "footer"))

    accent: Accent = INHERIT
    thumbnail: str | None = None

    key: Key | None = None
    footer: tuple[LayoutNode[RenderTargetT, ContextT], ...] = field(default=(), kw_only=True)
    ref: Ref | None = field(default=None, kw_only=True, repr=False)


@dataclass(frozen=True, slots=True)
class Article[RenderTargetT = RenderTarget, ContextT = object](Container[RenderTargetT, ContextT], _SectionHeading):
    """A self-contained block that stands on its own; see `Section` for the extras."""

    STRUCTURE: ClassVar[Structure] = Structure(layout=("children",), query=("heading", "children"))

    heading: Heading
    accent: Accent = INHERIT
    thumbnail: str | None = None


@dataclass(frozen=True, slots=True)
class Aside[RenderTargetT = RenderTarget, ContextT = object](Container[RenderTargetT, ContextT]):
    tone: Tone | Role = Tone.NEUTRAL


@dataclass(frozen=True, slots=True)
class Heading(Adaptable[RenderTarget]):
    content: TextLike
    level: int = 2
    importance: Importance = Importance.HIGH


@dataclass(frozen=True, slots=True)
class Paragraph(Adaptable[RenderTarget]):
    content: TextLike
    importance: Importance = Importance.NORMAL

    key: Key | None = None
    ref: Ref | None = field(default=None, kw_only=True, repr=False)


@dataclass(frozen=True, slots=True)
class ListItem:
    """One list entry.

    ``fallbacks`` are shorter forms of ``content``, tried in order under budget pressure.
    The largest entry steps down first. A spilling list hides whole entries only after
    every ladder is exhausted, lowest ``importance`` first.
    """

    key: Key | None
    content: Text
    importance: Importance = Importance.NORMAL
    fallbacks: tuple[Text, ...] = ()
    ref: Ref | None = field(default=None, kw_only=True, repr=False)

    def __init__(
        self,
        key: Key | None,
        content: TextLike,
        importance: Importance = Importance.NORMAL,
        fallbacks: Iterable[TextLike] = (),
        *,
        ref: Ref | None = None,
    ) -> None:
        object.__setattr__(self, "key", key)
        object.__setattr__(self, "ref", ref)
        object.__setattr__(self, "content", Text(content))
        object.__setattr__(self, "importance", importance)
        object.__setattr__(self, "fallbacks", tuple(Text(value) for value in fallbacks))


@dataclass(frozen=True, slots=True)
class List(Adaptable[RenderTarget]):
    """A keyed list with application-owned or remembered paging.

    page_size limits item count but allows further splits to fit. group_size
    fixes consecutive groups: each group must fit using permitted adaptations
    or planning fails. Inside `Truncated`, a fixed group may shorten its items.
    With split_footer, a group too big for one page is split instead, with
    split_footer(page, pages) under each part. Ordered numbering spans the full list.
    With flows, the list has no pager: its lines continue in the enclosing region.
    """

    STRUCTURE: ClassVar[Structure] = Structure(query=("items",))
    DEFAULTS: ClassVar[frozenset[str]] = frozenset({"page_size"})

    items: tuple[ListItem, ...]
    key: Key | None
    ordered: bool = False
    page_size: int | None = None
    page: PageOwnership = FIRST_PAGE
    markers: bool = field(default=True, kw_only=True)
    group_size: int | None = field(default=None, kw_only=True)
    split_footer: Callable[[int, int], TextLike] | None = field(default=None, kw_only=True, compare=False)
    flows: bool = field(default=False, kw_only=True)
    unset: frozenset[str] = field(default=frozenset(), kw_only=True)
    """Arguments the author left out, which a `ui.defaults` rule may fill in."""
    ref: Ref | None = field(default=None, kw_only=True, repr=False)

    @property
    def group_count(self) -> int | None:
        """Count authored groups, without claiming that they fit the target."""
        return (len(self.items) + self.group_size - 1) // self.group_size if self.group_size is not None else None

    def __post_init__(self) -> None:
        if self.group_size is not None:
            validate_size(self.group_size, name="List.group_size")
        if self.group_size is not None and self.page_size is not None:
            message = "choose group_size for fixed groups or page_size for a maximum"
            raise ValueError(message)
        if self.split_footer is not None and self.group_size is None:
            message = "List.split_footer needs group_size; other lists already split to fit"
            raise ValueError(message)
        if self.page_size is not None:
            validate_size(self.page_size, name="List.page_size")
        if self.flows and (self.page_size is not None or self.group_size is not None):
            message = "a flowing list has no pages of its own; drop page_size and group_size"
            raise ValueError(message)


@dataclass(frozen=True, slots=True)
class Field:
    """One labelled value.

    ``fallbacks`` are shorter forms of ``value``, tried in order when the block is under
    budget pressure — a count where the full form is a hundred links. A field steps down
    its own ladder independently of its neighbours and is never dropped whole.
    """

    key: Key | None
    label: Text
    value: Text
    importance: Importance = Importance.NORMAL
    fallbacks: tuple[Text, ...] = ()
    ref: Ref | None = field(default=None, kw_only=True, repr=False)

    def __init__(
        self,
        key: Key | None,
        label: TextLike,
        value: TextLike,
        importance: Importance = Importance.NORMAL,
        fallbacks: Iterable[TextLike] = (),
        *,
        ref: Ref | None = None,
    ) -> None:
        object.__setattr__(self, "key", key)
        object.__setattr__(self, "ref", ref)
        object.__setattr__(self, "label", Text(label))
        object.__setattr__(self, "value", Text(value))
        object.__setattr__(self, "importance", importance)
        object.__setattr__(self, "fallbacks", tuple(Text(fallback) for fallback in fallbacks))


@dataclass(frozen=True, slots=True)
class Fields(Adaptable[RenderTarget]):
    STRUCTURE: ClassVar[Structure] = Structure(query=("fields",))

    fields: tuple[Field, ...]


@dataclass(frozen=True, slots=True)
class Column:
    key: Key | None
    heading: Text

    def __init__(self, key: Key | None, heading: TextLike) -> None:
        object.__setattr__(self, "key", key)
        object.__setattr__(self, "heading", Text(heading))


@dataclass(frozen=True, slots=True)
class Columns:
    STRUCTURE: ClassVar[Structure] = Structure(query=("columns",))

    columns: tuple[Column, ...]


@dataclass(frozen=True, slots=True)
class TableRow:
    key: Key | None
    cells: tuple[Text, ...]
    ref: Ref | None = field(default=None, kw_only=True, repr=False)

    def __init__(self, key: Key | None, cells: tuple[TextLike, ...], *, ref: Ref | None = None) -> None:
        object.__setattr__(self, "key", key)
        object.__setattr__(self, "ref", ref)
        object.__setattr__(self, "cells", tuple(Text(cell) for cell in cells))


@dataclass(frozen=True, slots=True)
class Table(Adaptable[RenderTarget]):
    STRUCTURE: ClassVar[Structure] = Structure(query=("columns", "rows"))
    DEFAULTS: ClassVar[frozenset[str]] = frozenset({"display"})

    columns: Columns
    rows: tuple[TableRow, ...]
    key: Key | None
    display: TableDisplay = TableDisplay.AUTO
    flexibility: Flexibility = Flexibility.NORMAL
    unset: frozenset[str] = field(default=frozenset(), kw_only=True)
    """Arguments the author left out, which a `ui.defaults` rule may fill in."""
    ref: Ref | None = field(default=None, kw_only=True, repr=False)

    def __post_init__(self) -> None:
        if not self.columns.columns:
            message = "Table needs at least one column"
            raise ValueError(message)
        width = len(self.columns.columns)
        if row := next((row for row in self.rows if len(row.cells) != width), None):
            message = f"Table row {row.key!r} has {len(row.cells)} cells for {width} columns"
            raise ValueError(message)


@dataclass(frozen=True, slots=True)
class Divider(Adaptable[RenderTarget]):
    """A thematic break between groups of content."""


@dataclass(frozen=True, slots=True)
class Note(Adaptable[RenderTarget]):
    """Small print: an id, a timestamp, a caveat the reader may skip."""

    content: TextLike
    importance: Importance = Importance.LOW


@dataclass(frozen=True, slots=True)
class Quote(Adaptable[RenderTarget]):
    content: TextLike
    attribution: TextLike | None = None


@dataclass(frozen=True, slots=True)
class Code(Adaptable[RenderTarget]):
    content: TextLike
    language: str = ""
    importance: Importance = Importance.NORMAL


@dataclass(frozen=True, slots=True)
class Lines(Container[RenderTarget]):
    """Unbulleted entries that can share a text block."""

    children: tuple[Paragraph, ...]
    separator: str = "\n"


@dataclass(frozen=True, slots=True)
class MediaItem:
    key: Key | None
    source: str | Asset
    description: TextLike | None = None
    spoiler: bool = False

    def __post_init__(self) -> None:
        if isinstance(self.source, Asset):
            # A hosted file is already a URL. Adapters only upload local assets.
            if (url := self.source.url) is not None:
                object.__setattr__(self, "source", url)
        elif http_url(self.source) is None:
            message = "MediaItem requires a file asset or an absolute HTTP(S) URL."
            raise ValueError(message)


@dataclass(frozen=True, slots=True)
class Figure(Adaptable[RenderTarget]):
    STRUCTURE: ClassVar[Structure] = Structure(query=("media",))

    media: MediaItem
    caption: TextLike | None = None


@dataclass(frozen=True, slots=True)
class Media(Adaptable[RenderTarget]):
    STRUCTURE: ClassVar[Structure] = Structure(query=("items",))

    items: tuple[MediaItem, ...]
    key: Key | None
    display: MediaDisplay = MediaDisplay.AUTO
    flexibility: Flexibility = Flexibility.NORMAL
    ref: Ref | None = field(default=None, kw_only=True, repr=False)


@dataclass(frozen=True, slots=True)
class Summary:
    content: TextLike


@dataclass(frozen=True, slots=True)
class Details[RenderTargetT = RenderTarget, ContextT = object](Adaptable[RenderTargetT, ContextT]):
    STRUCTURE: ClassVar[Structure] = Structure(layout=("children",), query=("summary", "children"))

    key: Key | None
    summary: Summary
    children: tuple[LayoutNode[RenderTargetT, ContextT], ...]
    open: DisclosureOwnership[ContextT] = CLOSED
    ref: Ref | None = field(default=None, kw_only=True, repr=False)


@dataclass(frozen=True, slots=True)
class Toggle[ContextT = object](Adaptable[RenderTarget, ContextT]):
    """One keyed boolean control with explicit state ownership."""

    key: Key | None
    label: TextLike
    on: ToggleOwnership[ContextT]
    on_label: TextLike | None = None
    off_label: TextLike | None = None
    tone: Tone | Role = Tone.NEUTRAL
    available: bool = True
    emoji: Emoji | None = field(default=None, kw_only=True)
    ref: Ref | None = field(default=None, kw_only=True, repr=False)


@dataclass(frozen=True, slots=True)
class Download(Adaptable[RenderTarget]):
    """A visible file control whose asset is declared at its point of use."""

    key: Key | None
    label: TextLike | None
    asset: Asset
    description: TextLike | None = None
    emphasis: Emphasis = Emphasis.NORMAL
    spoiler: bool = False
    ref: Ref | None = field(default=None, kw_only=True, repr=False)


@dataclass(frozen=True, slots=True)
class Status(Adaptable[RenderTarget]):
    content: TextLike
    tone: Tone | Role = Tone.NEUTRAL
    emphasis: Emphasis = Emphasis.NORMAL


@dataclass(frozen=True, slots=True)
class ProgressBar(Adaptable[RenderTarget]):
    value: float
    label: TextLike | None = None
    maximum: float = 1.0

    def __post_init__(self) -> None:
        if isinstance(self.maximum, bool) or not 0 < self.maximum < inf:
            message = "progress maximum must be finite and positive"
            raise ValueError(message)
        if isinstance(self.value, bool) or not 0 <= self.value <= self.maximum:
            message = "progress value must be between zero and the maximum"
            raise ValueError(message)


@dataclass(frozen=True, slots=True)
class Metric(Adaptable[RenderTarget]):
    value: int | float | str
    label: TextLike
    unit: str | None = None


@dataclass(frozen=True, slots=True)
class Timestamp(Adaptable[RenderTarget]):
    """An aware instant plus a portable display preference."""

    instant: datetime
    style: TimeStyle = TimeStyle.SHORT_DATETIME
    label: TextLike | None = None

    def as_text(self) -> Text:
        return timestamp_text(self.instant, style=self.style.value)


@dataclass(frozen=True, slots=True)
class ZonedTimestamp(Adaptable[RenderTarget]):
    """An exact instant rendered visibly in its named timezone."""

    value: ZonedDateTime
    label: TextLike | None = None


@dataclass(frozen=True, slots=True)
class FormTrigger[ContextT = object](Adaptable[RenderTarget, ContextT]):
    """A content entry point that presents a portable form."""

    key: Key | None
    label: TextLike
    spec: FormSpec[ContextT]
    """A presentable spec, which carries the submission handler and action mode."""
    tone: Tone | Role = Tone.NEUTRAL
    emphasis: Emphasis = Emphasis.NORMAL
    guard: Guard | None = None
    """Admission for the press that opens the form; the submission is not re-admitted."""
    record: HistoryRecorder | None = None
    """Reserve the submission under the trigger label unless the recorder overrides it."""
    unavailable: TextLike | None = None
    """Reject a submission with this notice once a newer render has dropped the trigger.

    None keeps the opened form submittable after its trigger disappears.
    """

    available: bool = field(default=True, kw_only=True)
    emoji: Emoji | None = field(default=None, kw_only=True)
    ref: Ref | None = field(default=None, kw_only=True, repr=False)

    def __post_init__(self) -> None:
        if self.spec.on_submit is None:
            message = "a FormTrigger needs a spec with on_submit; see FormSpec.of"
            raise TypeError(message)

    @property
    def on_submit(self) -> SubmitHandler[ContextT]:
        handler = self.spec.on_submit
        assert handler is not None, "checked on construction"
        return handler

    @property
    def mode(self) -> ActionMode:
        return self.spec.mode


@dataclass(frozen=True, slots=True)
class Press(Generic[ActionContextT]):  # noqa: UP046 - a portable press also accepts a specific request.
    """A destination that runs a callback on the screen showing the control."""

    handler: PressHandler[ActionContextT]
    policy: CommandPolicy = CommandPolicy()
    record: HistoryRecorder | None = None
    """Reserve the press under the action label unless the recorder overrides it."""


@dataclass(frozen=True, slots=True)
class Action(Generic[ActionContextT]):  # noqa: UP046 - a portable action also accepts a specific request.
    """A command button.

    A `Press` can use the live screen's state and stops working with it. A `RouteRef` carries
    only its arguments, and works for as long as the host keeps the route.
    """

    key: Key | None
    label: TextLike
    destination: Press[ActionContextT] | RouteRef
    tone: Tone | Role = Tone.NEUTRAL
    emphasis: Emphasis = Emphasis.NORMAL
    available: bool = True
    allow_grouping: bool | None = None
    """Whether a callback may fold into a select menu. Routes always stay buttons."""
    emoji: Emoji | None = field(default=None, kw_only=True)
    ref: Ref | None = field(default=None, kw_only=True, repr=False)

    @property
    def on_trigger(self) -> PressHandler[ActionContextT]:
        """The callback, for actions known to have one."""
        if isinstance(self.destination, RouteRef):
            message = f"action {self.key!r} goes to a route and has no callback"
            raise TypeError(message)
        return self.destination.handler


@dataclass(frozen=True, slots=True)
class Link:
    key: Key | None
    label: TextLike
    url: str
    emphasis: Emphasis = Emphasis.NORMAL
    emoji: Emoji | None = field(default=None, kw_only=True)
    ref: Ref | None = field(default=None, kw_only=True, repr=False)

    def __post_init__(self) -> None:
        if http_url(self.url) is None:
            message = "Link requires an absolute HTTP(S) URL"
            raise ValueError(message)


@dataclass(frozen=True, slots=True)
class ActionRow[ContextT = object](Adaptable[RenderTarget, ContextT]):
    STRUCTURE: ClassVar[Structure] = Structure(query=("controls",))

    key: Key | None
    controls: tuple[Action[ContextT] | Link | Toggle[ContextT] | FormTrigger[ContextT], ...]
    ref: Ref | None = field(default=None, kw_only=True, repr=False)


@dataclass(frozen=True, slots=True)
class ActionGroup[ContextT = object]:
    """Secondary commands that belong together, for the ``more`` argument of `actions`."""

    controls: tuple[Action[ContextT] | Link | Toggle[ContextT] | FormTrigger[ContextT], ...]
    label: TextLike | None = None


@dataclass(frozen=True, slots=True)
class MoreGroup:
    """How many consecutive items of an `Actions` form one group of its overflow menu."""

    size: int
    label: TextLike | None = None


@dataclass(frozen=True, slots=True)
class Actions[ContextT = object](Adaptable[RenderTarget, ContextT]):
    """A set of controls that the planner lays out together.

    Shown as buttons, the controls keep their order and share rows, so a toggle or form can sit
    beside the actions it belongs with. When space is
    short, the planner may fold plain actions into a select menu; links, controls that go to
    a route, toggles, and forms always stay buttons.
    """

    STRUCTURE: ClassVar[Structure] = Structure(query=("items",))

    items: tuple[
        Action[ContextT] | Link | Toggle[ContextT] | FormTrigger[ContextT],
        ...,
    ]
    key: Key | None
    overflow: ControlOverflow = ControlOverflow.MENU
    flexibility: Flexibility = Flexibility.NORMAL
    more: tuple[MoreGroup, ...] = ()
    """Groups covering the last items, which are secondary. Targets with an overflow menu keep them behind one button."""
    ref: Ref | None = field(default=None, kw_only=True, repr=False)


@dataclass(frozen=True, slots=True)
class Choice[KeyT: Key = str]:
    key: KeyT
    label: TextLike
    description: TextLike | None = None
    available: bool = True
    tone: Tone | Role = Tone.NEUTRAL
    emoji: Emoji | None = field(default=None, kw_only=True)
    ref: Ref | None = field(default=None, kw_only=True, repr=False)


@dataclass(frozen=True, slots=True)
class ChoiceRow[KeyT: Key = str]:
    """Choices that sit side by side, like one row of seats. ``label`` names the row."""

    choices: tuple[Choice[KeyT], ...]
    label: TextLike | None = None


@dataclass(frozen=True, slots=True)
class EntityChoice:
    ref: EntityRef
    label: TextLike
    description: TextLike | None = None
    available: bool = True


def _validate_selection(selected: tuple[Key | EntityRef, ...], minimum: int, maximum: int) -> None:
    if any(isinstance(bound, bool) or not isinstance(bound, int) for bound in (minimum, maximum)):
        message = "choice bounds must be integers"
        raise TypeError(message)
    if maximum < 1 or not 0 <= minimum <= maximum:
        message = "choices require 0 <= minimum <= maximum and a positive maximum"
        raise ValueError(message)
    if len(set(selected)) != len(selected) or len(selected) > maximum:
        message = "selection must contain distinct keys within the maximum"
        raise ValueError(message)


@dataclass(frozen=True, slots=True)
class RoutedSelection:
    """Submit the picked keys to a route. ``value`` marks the options shown as selected."""

    value: tuple[Key, ...]
    route: RouteRef


@dataclass(frozen=True, slots=True)
class Choices[ContextT = object](Adaptable[RenderTarget, ContextT]):
    """Let the reader select between minimum and maximum options.

    The application supplies the selected keys and handles requested changes.
    Minimum zero permits an empty selection where the target supports clearing.

    ``rows`` arranges the same choices where position means something, such as a seat
    map. Targets then prefer buttons in those rows, where each press adds or removes one
    choice, and fall back to a menu whose options carry their row label.
    """

    STRUCTURE: ClassVar[Structure] = Structure(query=("choices",))

    key: Key | None
    choices: tuple[Choice[Key], ...]
    selection: ChoiceOwnership[ContextT] | RoutedSelection
    minimum: int = 1
    maximum: int = 1
    flexibility: Flexibility = Flexibility.NORMAL
    available: bool = field(default=True, kw_only=True)
    retained: bool = field(default=True, kw_only=True)
    rows: tuple[ChoiceRow[Key], ...] = field(default=(), kw_only=True)
    placeholder: TextLike | None = field(default=None, kw_only=True)
    """Shown in a menu while nothing is selected."""
    ref: Ref | None = field(default=None, kw_only=True, repr=False)

    def __post_init__(self) -> None:
        if self.rows and tuple(choice for row in self.rows for choice in row.choices) != self.choices:
            message = "Choices.rows must hold exactly the choices, in order"
            raise ValueError(message)
        if self.rows and isinstance(self.selection, RoutedSelection):
            message = "choices that submit to a route cannot be arranged in rows"
            raise ValueError(message)
        if len({str(choice.key) for choice in self.choices}) != len(self.choices):
            message = "choice keys must be unique, also when written as text"
            raise ValueError(message)
        _validate_selection(self.selection.value, self.minimum, self.maximum)

    def windowed(
        self,
        listing: List | Truncated | None = None,
        *,
        continuation: Continuation | None = None,
        initial: Key | None = None,
        footer: TextLike | None = None,
    ) -> ChoiceWindow[ContextT]:
        """Page the menu and an optional matching bullet list together.

        With selection supplied, each change reports the full selection. A single
        pick replaces the previous one. Multiple picks replace only visible keys,
        preserving selections on other pages or hidden by a filter. Without a
        selection each submission is an independent command.

        Normally each list item has one option with the same key. For several
        commands per item, supply one unlabeled choice_row per list item in order.
        An empty row keeps the item visible without offering a command for it.
        Use initial to open at an item key and footer to explain a multi-page menu.
        """
        if self.rows and (listing is None or any(row.label is not None for row in self.rows)):
            message = "windowed choice rows need a matching list and no row labels"
            raise ValueError(message)
        # A window always draws a menu. Keep the grouping without also
        # indexing the individual buttons of a spatial choice grid.
        menu = replace(self, rows=()) if self.rows else self
        return ChoiceWindow(
            (listing, menu) if listing is not None else (menu,),
            option_counts=tuple(len(row.choices) for row in self.rows),
            continuation=continuation,
            initial=initial,
            footer=footer,
        )


@dataclass(frozen=True, slots=True)
class ChoiceWindow[ContextT = object](Group[RenderTarget, ContextT]):
    """A menu and its optional list of results, prepared together for a target."""

    children: tuple[Choices[ContextT]] | tuple[List | Truncated, Choices[ContextT]]
    option_counts: tuple[int, ...] = field(default=(), kw_only=True)
    continuation: Continuation | None = field(default=None, kw_only=True)
    initial: Key | None = field(default=None, kw_only=True)
    footer: TextLike | None = field(default=None, kw_only=True)

    def __post_init__(self) -> None:
        if len(self.children) not in (1, 2) or not isinstance(self.children[-1], Choices):
            message = "a choice window needs a menu following its optional bullet list"
            raise ValueError(message)
        menu = self.children[-1]
        if (
            isinstance(menu.selection, RoutedSelection)
            or menu.rows
            or not menu.choices
            or any(not choice.available for choice in menu.choices)
        ):
            message = "windowed choices require a flat menu of available options with a callback"
            raise ValueError(message)
        if not menu.retained and menu.minimum > 1:
            message = "windowed commands must allow a single pick on the last page"
            raise ValueError(message)
        if self.option_counts and (
            len(self.children) != 2 or min(self.option_counts) < 0 or sum(self.option_counts) != len(menu.choices)
        ):
            message = "windowed choice rows must account for every option"
            raise ValueError(message)
        if len(self.children) == 2:
            listing = self.children[0]
            rows = listing.node if isinstance(listing, Truncated) else listing
            if (
                not isinstance(rows, List)
                or rows.ordered
                or rows.flows
                or (
                    len(self.option_counts) != len(rows.items)
                    if self.option_counts
                    else tuple(item.key for item in rows.items) != tuple(option.key for option in menu.choices)
                )
            ):
                message = "windowed choices need a paginatable bullet list with matching option keys"
                raise ValueError(message)

    def needs_pages(self, capacity: int | None) -> bool:
        return capacity is not None and capacity > 0 and len(self.children[-1].choices) > capacity


@dataclass(frozen=True, slots=True)
class EntityPicker[ContextT = object](Adaptable[RenderTarget, ContextT]):
    """A picker over frontend-resolved entities with an optional enumerated fallback."""

    STRUCTURE: ClassVar[Structure] = Structure(query=("choices",))

    key: Key | None
    entity_type: EntityType
    choices: tuple[EntityChoice, ...]
    selection: EntityOwnership[ContextT]
    minimum: int = 1
    maximum: int = 1
    conversation_types: tuple[ConversationType, ...] = ()
    placeholder: TextLike | None = None
    flexibility: Flexibility = Flexibility.NORMAL
    ref: Ref | None = field(default=None, kw_only=True, repr=False)

    def __post_init__(self) -> None:
        _validate_selection(self.selection.value, self.minimum, self.maximum)
        if any(not self.entity_type.supports(ref.kind) for ref in self.selection.value):
            message = f"selection is incompatible with {self.entity_type.value} entity picker"
            raise ValueError(message)
        if len({choice.ref for choice in self.choices}) != len(self.choices):
            message = "entity fallback choices must have unique references"
            raise ValueError(message)
        if self.conversation_types and self.entity_type is not EntityType.CONVERSATION:
            message = "conversation_types is only valid for conversation entity pickers"
            raise ValueError(message)
        if any(not self.entity_type.supports(choice.ref.kind) for choice in self.choices):
            message = f"fallback choice is incompatible with {self.entity_type.value} entity picker"
            raise ValueError(message)


@dataclass(frozen=True, slots=True)
class ItemLabel:
    content: TextLike


@dataclass(frozen=True, slots=True)
class Item[RenderTargetT = RenderTarget, ContextT = object](Renderable[RenderTargetT, ContextT]):
    STRUCTURE: ClassVar[Structure] = Structure(layout=("children",), query=("label", "children"))

    key: str
    label: ItemLabel
    children: tuple[LayoutNode[RenderTargetT, ContextT], ...]
    summary: TextLike | None = None
    ref: Ref | None = field(default=None, kw_only=True, repr=False)


@dataclass(frozen=True, slots=True)
class Items[RenderTargetT = RenderTarget, ContextT = object](Adaptable[RenderTargetT, ContextT]):
    STRUCTURE: ClassVar[Structure] = Structure(nested=(("items", "children"),))

    key: Key | None
    items: tuple[Item[RenderTargetT, ContextT], ...]
    opened: ItemOwnership[ContextT] = UNOPENED
    display: ItemDisplay = ItemDisplay.AUTO
    flexibility: Flexibility = Flexibility.NORMAL
    ref: Ref | None = field(default=None, kw_only=True, repr=False)


@dataclass(frozen=True, slots=True)
class NavOption:
    key: str
    label: TextLike
    available: bool = True


@dataclass(frozen=True, slots=True)
class Navigation[ContextT = object](Adaptable[RenderTarget, ContextT]):
    STRUCTURE: ClassVar[Structure] = Structure(query=("options",))

    key: Key | None
    options: tuple[NavOption, ...]
    current: NavOwnership[ContextT] = FIRST_OPTION
    """`None` means the first available destination."""
    display: NavigationDisplay = NavigationDisplay.AUTO
    flexibility: Flexibility = Flexibility.STABLE
    ref: Ref | None = field(default=None, kw_only=True, repr=False)


@dataclass(frozen=True, slots=True)
class FallbackContent[RenderTargetT = RenderTarget, ContextT = object](Adaptable[RenderTargetT, ContextT]):
    """Complete replacements for one region, best first; see `fallback`."""

    STRUCTURE: ClassVar[Structure] = Structure(layout=("primary", "alternates"))

    primary: LayoutNode[RenderTargetT, ContextT]
    alternates: tuple[LayoutNode[RenderTargetT, ContextT], ...]
    ref: Ref | None = field(default=None, kw_only=True, repr=False)

    def __post_init__(self) -> None:
        if not self.alternates:
            message = "FallbackContent needs at least one alternate"
            raise ValueError(message)


@dataclass(frozen=True, slots=True)
class Paginated[RenderTargetT = RenderTarget, ContextT = object](Container[RenderTargetT, ContextT]):
    """A jointly allocated page region with persistent content and independent position.

    Headers and footers repeat within this region. Nested regions retain their own
    positions; their maximum page costs count against the containing region.
    """

    STRUCTURE: ClassVar[Structure] = Structure(layout=("header", "children", "footer"))
    DEFAULTS: ClassVar[frozenset[str]] = frozenset({"page_size"})

    key: Key | None
    title: TextLike
    header: tuple[LayoutNode[RenderTargetT, ContextT], ...] = ()
    footer: tuple[LayoutNode[RenderTargetT, ContextT], ...] = ()
    page: PageOwnership = FIRST_PAGE
    page_size: int | None = None
    unset: frozenset[str] = field(default=frozenset(), kw_only=True)
    """Arguments the author left out, which a `ui.defaults` rule may fill in."""
    ref: Ref | None = field(default=None, kw_only=True, repr=False)

    def __post_init__(self) -> None:
        if self.page_size is not None:
            validate_size(self.page_size, name="region page_size")


type SemanticLeaf[ContextT = object] = (
    Heading
    | Paragraph
    | Note
    | Divider
    | Quote
    | Code
    | Toggle[ContextT]
    | Download
    | Status
    | ProgressBar
    | Metric
    | Timestamp
    | ZonedTimestamp
    | FormTrigger[ContextT]
    | Choices[ContextT]
    | EntityPicker[ContextT]
)
"""Portable nodes indexed as a single unit. Choices with explicit rows expand into controls."""


type SemanticNode[RenderTargetT = RenderTarget, ContextT = object] = (
    SemanticLeaf[ContextT]
    | Group[RenderTargetT, ContextT]
    | Stack[RenderTargetT, ContextT]
    | Cluster[RenderTargetT, ContextT]
    | Themed[RenderTargetT, ContextT]
    | Section[RenderTargetT, ContextT]
    | Article[RenderTargetT, ContextT]
    | Aside[RenderTargetT, ContextT]
    | Details[RenderTargetT, ContextT]
    | Items[RenderTargetT, ContextT]
    | List
    | Fields
    | Table
    | Lines
    | Figure
    | Media
    | ActionRow[ContextT]
    | Actions[ContextT]
    | ChoiceWindow[ContextT]
    | Navigation[ContextT]
)
"""The framework's semantic node types, each describing content rather than target widgets.

Leaves such as Paragraph are portable. Containers retain any target restrictions imposed
by their children, so a stack containing a Discord-only primitive is also Discord-only.
"""

type Adaptation[RenderTargetT = RenderTarget, ContextT = object] = (
    Truncated[RenderTargetT, ContextT]
    | Spilled[RenderTargetT, ContextT]
    | OptionalContent[RenderTargetT, ContextT]
    | BestEffort[RenderTargetT, ContextT]
    | Intact[RenderTargetT, ContextT]
    | Budgeted[RenderTargetT, ContextT]
    | Unbreakable[RenderTargetT, ContextT]
    | KeepWithNext[RenderTargetT, ContextT]
    | Paged[RenderTargetT, ContextT]
    | Paginated[RenderTargetT, ContextT]
)
type AnyLayoutNode = LayoutNode[Any, Any]
"""A node whose dialect is deliberately not tracked.

What the planner, the tree rewriters and the runtime walk. They rewrite whatever they are
handed and leave the dialect judgement to the target's dialect, so narrowing them to the
portable default would be a claim none of them makes.
"""

type PortableNode[RenderTargetT = RenderTarget, ContextT = object] = (
    SemanticNode[RenderTargetT, ContextT]
    | Adaptation[RenderTargetT, ContextT]
    | FallbackContent[RenderTargetT, ContextT]
)
"""The closed portable vocabulary: what every planner backend must answer for.

`LayoutNode` minus the open `Renderable` escape. A traversal that matches over this union
can be proven exhaustive, which `AnyLayoutNode` structurally cannot.
"""
type BuiltinLayoutNode = SemanticNode | Adaptation | FallbackContent | NativeNode[Any, Any] | Boundary[Any, Any]
"""Every layout node the framework itself ships, as classes an `isinstance` can test.

The closed spelling of `LayoutNode`, which is open at its `Renderable` arm. "Builtin" is
the operative word: a caller's own `Renderable` is a layout node and is deliberately not
one of these, which is what the Discord lowering needs to say when it meets one.
"""
type LayoutNode[RenderTargetT = RenderTarget, ContextT = object] = Renderable[RenderTargetT, ContextT]
"""An authored node, including custom Renderable subclasses.

Renderable is the capability a class declares by inheritance; LayoutNode names the
same type when referring to its place in the authored layout tree.
This open type does not support exhaustive matching. Use PortableNode for the closed
portable vocabulary or BuiltinLayoutNode for all framework-defined nodes.
"""


type Conditional[ItemT] = ItemT | Literal[False, ""] | None
"""One value, or an omitted one.

``None``, ``False`` and ``""`` are skipped so ``cond and node`` composes directly, including
``text and node`` for a string condition. ``True`` is deliberately *not* accepted: ``x and y``
evaluates to ``y`` or to the falsy ``x``, so a bare ``True`` can only come from a mistake. The
same narrowness makes ``count and node`` and ``items and node`` type errors rather than a stray
``0`` or ``[]``; write ``bool(items) and node``.
"""


def omitted(value: object) -> TypeIs[Literal[False, ""] | None]:
    """Whether `value` is an entry left out by `cond and node`. See `Conditional`."""
    return value is None or value is False or value == ""


@dataclass(frozen=True, slots=True)
class Document[RenderTargetT = RenderTarget, ContextT = object]:
    """The layout to display, together with the files that layout needs.

    A component can return a Document when it needs to declare assets as well as
    content. Returning a node or a sequence of nodes is shorthand for a document
    without separate asset declarations; `Document.of` normalizes those forms before planning.
    """

    STRUCTURE: ClassVar[Structure] = Structure(layout=("children",))

    children: tuple[LayoutNode[RenderTargetT, ContextT], ...]
    assets: tuple[Asset, ...] = ()
    key: Key | None = None

    @staticmethod
    def of[R, C](rendered: DocumentLike[R, C]) -> Document[R, C]:
        """Normalize one node or node sequence into a complete document."""
        if isinstance(rendered, Document):
            return rendered
        if isinstance(rendered, str | bytes):
            # A string is a Sequence, so the branch below would take one apart into a node per
            # character and plan it. Text is not a render result; the factories promote it.
            message = "render() returned text; wrap it in a node, e.g. `return ui.paragraph(...)`"
            raise LayoutInvariantError(message)
        if isinstance(rendered, Sequence):
            return Document(tuple(node for node in rendered if not omitted(node)))
        return Document((rendered,))


type DocumentLike[RenderTargetT = RenderTarget, ContextT = object] = (
    Document[RenderTargetT, ContextT]
    | LayoutNode[RenderTargetT, ContextT]
    | Sequence[Conditional[LayoutNode[RenderTargetT, ContextT]]]
)


def _node_types(annotation: object) -> Iterator[type]:
    """Flatten aliases and unions into concrete classes for runtime membership tests.

    Parameterized containers have a runtime origin rather than being classes themselves;
    follow that origin so generic layout nodes remain in the accepted vocabulary.
    """
    if isinstance(annotation, TypeAliasType):
        yield from _node_types(annotation.__value__)
    elif isinstance(annotation, UnionType):
        for member in get_args(annotation):
            yield from _node_types(member)
    elif isinstance(annotation, type):
        yield annotation
    elif isinstance(origin := get_origin(annotation), type):
        yield origin
    elif isinstance(origin, TypeAliasType):
        # A subscripted alias like `SemanticNode[RenderTargetT]`: its origin is the alias
        # itself, so recurse into it the same way an unsubscripted alias is flattened.
        yield from _node_types(origin)


# Derived from the union rather than hand-listed, so a new node type is accepted the moment
# it joins `BuiltinLayoutNode`.
_BUILTIN_TYPES: tuple[type, ...] = tuple(_node_types(BuiltinLayoutNode))
_PORTABLE_TYPES: tuple[type, ...] = tuple(_node_types(PortableNode))


_LEAF_TYPES = tuple(_node_types(SemanticLeaf))


def is_semantic_leaf(value: object) -> TypeIs[SemanticLeaf[Any]]:
    return isinstance(value, _LEAF_TYPES)


def is_layout_node(value: object) -> TypeIs[Renderable[Any, Any]]:
    """Whether value inherits Renderable, including application-defined layout nodes.

    Use is_builtin_layout_node when a traversal requires the framework's closed union.
    """
    return isinstance(value, Renderable)


def is_builtin_layout_node(value: object) -> TypeIs[BuiltinLayoutNode]:
    """Whether value belongs to the framework-defined layout vocabulary."""
    return isinstance(value, _BUILTIN_TYPES)


def is_portable_node(value: object) -> TypeIs[PortableNode[Any]]:
    """True when `value` belongs to the closed portable vocabulary every planner answers for.

    Distinguishes the portable union from the `Renderable` escape hatch: a Discord primitive
    is a layout node but not a portable one.
    """
    return isinstance(value, _PORTABLE_TYPES)


# Positional-only throughout. The arity ladder exists to union each rung's render target into the
# result, which a `*args` signature cannot express; but the implementation *is* variadic, so
# an overload naming its parameters would promise a keyword call the implementation cannot
# accept, and the two signatures would not agree.
@overload
def fallback[FirstT, SecondT](
    primary: LayoutNode[FirstT], alternate: LayoutNode[SecondT], /, *, ref: Ref | None = None
) -> FallbackContent[FirstT | SecondT]: ...


@overload
def fallback[FirstT, SecondT, ThirdT](
    primary: LayoutNode[FirstT],
    first: LayoutNode[SecondT],
    second: LayoutNode[ThirdT],
    /,
    *,
    ref: Ref | None = None,
) -> FallbackContent[FirstT | SecondT | ThirdT]: ...


@overload
def fallback[FirstT, SecondT, ThirdT, FourthT](
    primary: LayoutNode[FirstT],
    first: LayoutNode[SecondT],
    second: LayoutNode[ThirdT],
    third: LayoutNode[FourthT],
    /,
    *,
    ref: Ref | None = None,
) -> FallbackContent[FirstT | SecondT | ThirdT | FourthT]: ...


@overload
def fallback[FirstT, SecondT, ThirdT, FourthT, FifthT](
    primary: LayoutNode[FirstT],
    first: LayoutNode[SecondT],
    second: LayoutNode[ThirdT],
    third: LayoutNode[FourthT],
    fourth: LayoutNode[FifthT],
    /,
    *,
    ref: Ref | None = None,
) -> FallbackContent[FirstT | SecondT | ThirdT | FourthT | FifthT]: ...


@overload
def fallback(primary: AnyLayoutNode, /, *alternates: AnyLayoutNode, ref: Ref | None = None) -> FallbackContent[Any]: ...


def fallback(primary: AnyLayoutNode, /, *alternates: AnyLayoutNode, ref: Ref | None = None) -> FallbackContent[Any]:
    """Replace a region with the first of ``alternates`` that fits when ``primary`` does not.

    Each alternate is independent content with its own keys, controls, and layout scopes;
    nothing relates it to ``primary``. The planner reports every rung after the first as a
    replacement, which strict mode rejects. Content elsewhere can find out which one was used from
    its ``ref``, as ``ctx.plan[ref].form`` in a `context`. To show the same content another way, with keys
    and behavior checked against it, use `presentations.alternatives` instead.
    """
    if not alternates:
        message = "Provide at least one alternate"
        raise ValueError(message)
    return FallbackContent(primary, alternates, ref=ref)


__all__ = [
    "CLOSED",
    "FIRST_OPTION",
    "UNOPENED",
    "Action",
    "ActionGroup",
    "ActionRow",
    "Actions",
    "Adaptation",
    "AnyLayoutNode",
    "Article",
    "Aside",
    "Boundary",
    "Choice",
    "ChoiceOwnership",
    "ChoiceRow",
    "ChoiceWindow",
    "Choices",
    "Cluster",
    "Code",
    "Column",
    "Columns",
    "Contextual",
    "ControlOverflow",
    "Controlled",
    "Details",
    "DisclosureOwnership",
    "Divider",
    "Document",
    "DocumentLike",
    "Download",
    "Emphasis",
    "EntityChoice",
    "EntityOwnership",
    "EntityPicker",
    "FallbackContent",
    "Field",
    "Fields",
    "Figure",
    "Flexibility",
    "FormTrigger",
    "Group",
    "Heading",
    "Item",
    "ItemDisplay",
    "ItemLabel",
    "ItemOwnership",
    "Items",
    "LayoutNode",
    "Lines",
    "Link",
    "List",
    "ListItem",
    "Media",
    "MediaDisplay",
    "MediaItem",
    "Metric",
    "NavOption",
    "NavOwnership",
    "Navigation",
    "NavigationDisplay",
    "Note",
    "Ownership",
    "Paginated",
    "Paragraph",
    "PortableNode",
    "Press",
    "ProgressBar",
    "Quote",
    "RoutedSelection",
    "Section",
    "SemanticNode",
    "Stack",
    "Status",
    "Summary",
    "Table",
    "TableDisplay",
    "TableRow",
    "Themed",
    "TimeStyle",
    "Timestamp",
    "Toggle",
    "ToggleOwnership",
    "Tone",
    "Uncontrolled",
    "ZonedTimestamp",
    "fallback",
    "is_builtin_layout_node",
    "is_layout_node",
    "is_portable_node",
]
