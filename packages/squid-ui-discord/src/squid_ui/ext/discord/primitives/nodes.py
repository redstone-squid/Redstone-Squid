"""Describe exact Discord widgets and the ways their content may shrink to fit.

The Discord planner converts semantic layout nodes into these primitives; applications
can also author them directly when they need a particular widget arrangement. Text is
kept whole unless a wrapper such as ``.truncate()`` allows otherwise, while Variants
offers alternative widget arrangements.
The planner fits the chosen primitives to target limits and produces a Scene for rendering.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Any, ClassVar, cast, overload

from squid_ui.authoring.adaptations import Adaptable, Wrapper
from squid_ui.authoring.semantic import Boundary
from squid_ui.content.emoji import Emoji
from squid_ui.content.entity import ConversationType, EntityRef, EntityType
from squid_ui.content.temporal import ZonedDateTime
from squid_ui.content.text import Text as TextExpression
from squid_ui.content.text import TextLike
from squid_ui.ext.discord.media import ThumbnailSize
from squid_ui.ext.discord.target_types import ClassicTarget, ComponentsV2Target, DiscordTarget
from squid_ui.interactions import (
    ActionBinding,
    ActionMode,
    BusySpec,
    EntitySelectionHandler,
    PressHandler,
    SelectionHandler,
)
from squid_ui.interactions.forms import FormBinding
from squid_ui.interactions.guards import Guard
from squid_ui.native import NativeNode, NativeValue
from squid_ui.palette import ActionStyle, Color
from squid_ui.paths import Position
from squid_ui.target_types import ExtensionKind, Renderable, Structure

if TYPE_CHECKING:
    from squid_ui.authoring.presentations import Correspondence
    from squid_ui.authoring.presentations import Fidelity as PresentationFidelity
    from squid_ui.ext.discord.planning.native_extensions import NativeComposition
    from squid_ui.runtime.histories import HistoryRecorder


class DiscordValue(NativeValue):
    __slots__ = ()


class DiscordNode[RenderTargetT = DiscordTarget, ContextT = object](
    DiscordValue, NativeNode[RenderTargetT, ContextT], Adaptable[RenderTargetT, ContextT]
):
    """An authorable Discord primitive, adaptable like the semantic nodes."""

    __slots__ = ()


@dataclass(frozen=True, slots=True)
class Text(DiscordNode[DiscordTarget]):
    content: TextLike
    priority: int = 0


@dataclass(frozen=True, slots=True)
class Heading(DiscordNode[DiscordTarget]):
    content: TextLike
    level: int = 2
    priority: int = 10


@dataclass(frozen=True, slots=True)
class Footer(DiscordNode[DiscordTarget]):
    """Small (`-#`) text at the card's foot; the first text to shrink when shrinking is allowed."""

    content: TextLike
    priority: int = -10


@dataclass(frozen=True, slots=True)
class Code(DiscordNode[DiscordTarget]):
    """Fenced code block; embedded fences are escaped so content cannot break out."""

    content: TextLike
    lang: str = ""
    priority: int = 0


@dataclass(frozen=True, slots=True)
class Lines(DiscordNode[DiscordTarget]):
    """A list of entries joined by ``join``; ``.spill()`` lets it end with "…and N more".

    Entries may span multiple lines themselves; spilling drops whole entries from the end.
    For shorter forms of an entry or a drop order, use ``ui.bullets`` with ``ui.bullet(...,
    fallbacks=..., importance=...)``.
    """

    lines: tuple[TextExpression, ...]
    join: str = "\n"
    priority: int = 0
    keys: tuple[str, ...] = ()
    """Stable entry identities, when a layout pager needs to reveal one."""

    def __init__(
        self, lines: tuple[TextLike, ...], join: str = "\n", priority: int = 0, keys: tuple[str, ...] = ()
    ) -> None:
        if keys and len(keys) != len(lines):
            message = "Lines.keys must identify every line"
            raise ValueError(message)
        object.__setattr__(self, "lines", tuple(TextExpression(line) for line in lines))
        object.__setattr__(self, "join", join)
        object.__setattr__(self, "priority", priority)
        object.__setattr__(self, "keys", keys)


@dataclass(frozen=True, slots=True)
class Time(DiscordNode[DiscordTarget]):
    """A typed instant retained through scene conversion."""

    instant: datetime
    style: str
    prefix: str | None = None


@dataclass(frozen=True, slots=True)
class ZonedTime(DiscordNode[DiscordTarget]):
    """An exact instant visibly retained with its named timezone."""

    value: ZonedDateTime
    prefix: str | None = None


@dataclass(frozen=True, slots=True)
class File(DiscordNode[ComponentsV2Target]):
    """A visible file component backed by a separately carried asset resource."""

    asset_key: str
    name: str
    media_type: str
    spoiler: bool = False


@dataclass(frozen=True, slots=True)
class Sep(DiscordNode[ComponentsV2Target]):
    large: bool = False
    visible: bool = True


@dataclass(frozen=True, slots=True)
class LinkButton(DiscordNode[DiscordTarget]):
    label: TextLike | None
    url: str
    emoji: Emoji | None = None
    disabled: bool = False


@dataclass(frozen=True, slots=True)
class PremiumButton(DiscordNode[DiscordTarget]):
    """A Discord premium button identified solely by its application SKU."""

    sku_id: int

    def __post_init__(self) -> None:
        if self.sku_id <= 0:
            message = "PremiumButton sku_id must be positive"
            raise ValueError(message)


@dataclass(frozen=True, slots=True)
class Button[ContextT = object](DiscordNode[DiscordTarget, ContextT]):
    """An interactive button whose handler runs through the mount's dispatch funnel."""

    label: TextLike | None
    on_click: PressHandler[ContextT]
    key: str
    style: ActionStyle = ActionStyle.SECONDARY
    emoji: Emoji | None = None
    disabled: bool = False
    mode: ActionMode = ActionMode.EXCLUSIVE
    guard: Guard | None = None
    busy: BusySpec | None = None
    record: HistoryRecorder | None = None
    """Record the press using the label or, for emoji-only buttons, the emoji name."""

    def __post_init__(self) -> None:
        if self.record is not None and self.mode is ActionMode.PARALLEL_READ:
            message = "a parallel-read button cannot record history"
            raise ValueError(message)


@dataclass(frozen=True, slots=True)
class FormButton[ContextT = object](Button[ContextT]):
    """A form-opening button with the form binding its handler uses.

    Keeping the binding separate from the callback lets the frontend resolve the
    current form when a submission arrives after the form has been refreshed.
    """

    form: FormBinding[ContextT] | None = None


@dataclass(frozen=True, slots=True)
class RoutedButton(DiscordNode[DiscordTarget]):
    """A button dispatched by a stable route ID instead of a mounted Python callback.

    The host can register the route after a restart and recover application state from
    its parameters. A mount's author lock and generation checks do not apply to routed
    buttons, even inside a mounted message; the route handler must check authorization.
    Build the ID with squid_ui.routing.Route so its format and length are validated.
    """

    label: TextLike | None
    route_id: str
    style: ActionStyle = ActionStyle.SECONDARY
    emoji: Emoji | None = None
    disabled: bool = False


@dataclass(frozen=True, slots=True)
class Option(DiscordValue):
    label: TextLike
    value: str
    description: TextLike | None = None
    default: bool = False
    emoji: Emoji | None = None


@dataclass(frozen=True, slots=True)
class SelectMenu[ContextT = object](DiscordNode[DiscordTarget, ContextT]):
    """A string select; occupies its own row when materialized."""

    STRUCTURE: ClassVar[Structure] = Structure(query=("options",))

    options: tuple[Option, ...]
    on_select: SelectionHandler[ContextT]
    key: str
    placeholder: TextLike | None = None
    min_values: int = 1
    max_values: int = 1
    disabled: bool = False
    mode: ActionMode = ActionMode.EXCLUSIVE
    routes: Mapping[str, ActionBinding] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class EntitySelect[ContextT = object](DiscordNode[DiscordTarget, ContextT]):
    """A frontend-resolved entity picker; occupies its own row."""

    entity_type: EntityType
    on_select: EntitySelectionHandler[ContextT]
    key: str
    placeholder: TextLike | None = None
    default_values: tuple[EntityRef, ...] = ()
    conversation_types: tuple[ConversationType, ...] = ()
    min_values: int = 1
    max_values: int = 1
    disabled: bool = False
    mode: ActionMode = ActionMode.EXCLUSIVE

    def __post_init__(self) -> None:
        if self.conversation_types and self.entity_type is not EntityType.CONVERSATION:
            message = "conversation_types is only valid for conversation entity selects"
            raise ValueError(message)
        if any(not self.entity_type.supports(value.kind) for value in self.default_values):
            message = f"default value is incompatible with {self.entity_type.value} entity select"
            raise ValueError(message)


@dataclass(frozen=True, slots=True)
class RoutedSelect(DiscordNode[DiscordTarget]):
    """A string select dispatched by its stable route id rather than a mount binding."""

    STRUCTURE: ClassVar[Structure] = Structure(query=("options",))

    options: tuple[Option, ...]
    route_id: str
    placeholder: TextLike | None = None
    min_values: int = 1
    max_values: int = 1
    disabled: bool = False


@dataclass(frozen=True, slots=True)
class RawItem(DiscordNode[DiscordTarget]):
    """Internal prepared target item retained until scene drawing."""

    factory: Callable[[], object]
    text_cost: int = 0
    component_cost: int = 1
    kind: str = "discord.raw"
    version: int = 0
    payload: Mapping[str, object] = field(default_factory=dict)
    composition: NativeComposition | None = field(default=None, kw_only=True)


# --- Classic message structure --------------------------------------------------------------
#
# These are as exact as `Row` and `Section` are, and gated the same way: a target that lacks
# `message.content` or `layout.embed` rejects them during validation. They live in the shared
# node union rather than a parallel IR so that one `Variants` ladder can offer a V2 rung and a
# classic rung for the same region.


@dataclass(frozen=True, slots=True)
class Content(DiscordNode[ClassicTarget]):
    """The classic message's content field, also used in reply previews and notifications.

    At most one may appear in a document, and Components V2 targets reject it.
    """

    content: TextLike
    priority: int = 0


type CardText = TextLike | Text
"""Text for an embed slot. Slots inherit permission to shorten from the card, as in `Card(...).truncate()`."""


def card_text(value: CardText) -> Text:
    """Normalize a card slot to a `Text` node."""
    return value if isinstance(value, Text) else Text(value)


@dataclass(frozen=True, slots=True)
class CardField(DiscordValue):
    """One embed field. A nested value, never a legal root node."""

    name: CardText
    value: CardText
    inline: bool = False


@dataclass(frozen=True, slots=True)
class CardAuthor(DiscordValue):
    name: CardText
    url: str | None = None
    icon_url: str | None = None


@dataclass(frozen=True, slots=True)
class CardFooter(DiscordValue):
    text: CardText
    icon_url: str | None = None


@dataclass(frozen=True, slots=True)
class CardMedia(DiscordValue):
    """An embed image or thumbnail. The description is kept even where Discord drops it."""

    url: str
    description: TextLike | None = None
    asset_name: str | None = None


@dataclass(frozen=True, slots=True)
class Card(DiscordNode[ClassicTarget]):
    """One embed: a titled, coloured, field-structured block beside the message text.

    ``children`` are description blocks, joined with blank lines in document order — one
    deterministic joining rule, so the same card always produces the same description and the
    same fingerprint.

    Text-bearing slots are kept whole unless the card is wrapped, as in ``Card(...).truncate()``.
    Server-generated embed properties — provider, video, and anything Discord fills in from a
    URL it unfurls — are not offered, because Squid cannot own what it did not write.
    """

    STRUCTURE: ClassVar[Structure] = Structure(layout=("children",))

    children: tuple[Node, ...] = ()
    title: CardText | None = None
    url: str | None = None
    fields: tuple[CardField, ...] = ()
    footer: CardFooter | None = None
    author: CardAuthor | None = None
    accent: Color | None = None
    image: CardMedia | None = None
    thumbnail: CardMedia | None = None
    timestamp: ZonedDateTime | datetime | None = None


class _ExtensionNode[RenderTargetT](DiscordNode[RenderTargetT]):
    """A native child can contain an extension with any registered payload type."""

    __slots__ = ()


@dataclass(frozen=True, slots=True)
class Extension[PayloadT = object, RenderTargetT = DiscordTarget](_ExtensionNode[RenderTargetT]):
    """Target extension with a mandatory portable fallback."""

    STRUCTURE: ClassVar[Structure] = Structure(layout=("fallback",))

    kind: ExtensionKind[PayloadT, Any]
    version: int
    payload: PayloadT
    fallback: Node


@dataclass(frozen=True, slots=True)
class OverflowItem[ContextT = object](DiscordValue):
    """One line of an `OverflowMenu`. A danger button is shown in red; other styles look the same."""

    STRUCTURE: ClassVar[Structure] = Structure(query=("control",))

    control: Button[ContextT] | RoutedButton | LinkButton
    description: TextLike | None = None


@dataclass(frozen=True, slots=True)
class OverflowGroup[ContextT = object](DiscordValue):
    """Adjacent items of an `OverflowMenu`, separated from other groups and optionally titled."""

    STRUCTURE: ClassVar[Structure] = Structure(query=("items",))

    items: tuple[OverflowItem[ContextT], ...]
    label: TextLike | None = None


@dataclass(frozen=True, slots=True)
class OverflowMenu[ContextT = object](DiscordNode[ComponentsV2Target, ContextT]):
    """A "\N{HORIZONTAL ELLIPSIS}" button that opens a list of actions, in a row of buttons or beside a section.

    The menu and each of its items count as components. Routed items only respond if the client's
    ``on_interaction`` calls `DiscordUIRuntime.dispatch_unmatched_control`.
    """

    STRUCTURE: ClassVar[Structure] = Structure(query=("groups",))

    groups: tuple[OverflowGroup[ContextT], ...]

    @property
    def items(self) -> tuple[OverflowItem[ContextT], ...]:
        """Every item, in display order."""
        return tuple(item for group in self.groups for item in group.items)


@dataclass(frozen=True, slots=True)
class Row[ContextT = object](DiscordNode[DiscordTarget, ContextT]):
    """An exact target row; invalid local structure is a planning error."""

    STRUCTURE: ClassVar[Structure] = Structure(query=("items",))

    items: tuple[LinkButton | PremiumButton | Button[ContextT] | RoutedButton | OverflowMenu[ContextT] | RawItem, ...]


@dataclass(frozen=True, slots=True)
class ControlGroup[ContextT = object](DiscordNode[DiscordTarget, ContextT]):
    """Buttons automatically arranged into as many valid target rows as needed."""

    STRUCTURE: ClassVar[Structure] = Structure(query=("items",))

    items: tuple[LinkButton | PremiumButton | Button[ContextT] | RoutedButton | OverflowMenu[ContextT] | RawItem, ...]


@dataclass(frozen=True, slots=True)
class Thumbnail(DiscordNode[ComponentsV2Target]):
    url: str
    description: TextLike | None = None
    spoiler: bool = False
    size: ThumbnailSize = ThumbnailSize.LARGE_RESPONSIVE


@dataclass(frozen=True, slots=True)
class GalleryItem(DiscordValue):
    """One gallery image with its accessible description and spoiler state."""

    url: str
    description: TextLike | None = None
    spoiler: bool = False
    asset_name: str | None = None


def normalize_gallery_item(value: str | GalleryItem) -> GalleryItem:
    """Promote a shorthand image URL to a complete gallery item."""
    return GalleryItem(value) if isinstance(value, str) else value


@dataclass(frozen=True, slots=True)
class Gallery(DiscordNode[ComponentsV2Target]):
    """One exact target gallery."""

    STRUCTURE: ClassVar[Structure] = Structure(query=("items",))

    items: tuple[GalleryItem, ...]

    def __init__(self, items: tuple[str | GalleryItem, ...]) -> None:
        object.__setattr__(self, "items", tuple(normalize_gallery_item(item) for item in items))


@dataclass(frozen=True, slots=True)
class MediaCollection(DiscordNode[ComponentsV2Target]):
    """Media automatically arranged into valid target galleries."""

    STRUCTURE: ClassVar[Structure] = Structure(query=("items",))

    items: tuple[GalleryItem, ...]

    def __init__(self, items: tuple[str | GalleryItem, ...]) -> None:
        object.__setattr__(self, "items", tuple(normalize_gallery_item(item) for item in items))


@dataclass(frozen=True, slots=True)
class Section[ContextT = object](DiscordNode[ComponentsV2Target, ContextT]):
    """An exact Components V2 section with up to three texts beside an accessory.

    Planning rejects excess text slots.
    """

    STRUCTURE: ClassVar[Structure] = Structure(query=("texts", "accessory"))

    texts: tuple[Text | Heading | Footer, ...]
    accessory: (
        Thumbnail | LinkButton | PremiumButton | Button[ContextT] | RoutedButton | OverflowMenu[ContextT] | RawItem
    )


@dataclass(frozen=True, slots=True)
class Panel[ContextT = object](DiscordNode[ComponentsV2Target, ContextT]):
    """A Container: children grouped under an optional accent colour."""

    STRUCTURE: ClassVar[Structure] = Structure(layout=("children",))

    children: tuple[Node[ContextT], ...]
    accent: Color | None = None
    spoiler: bool = False


@dataclass(frozen=True, slots=True)
class CollapsibleItem[ContextT = object](DiscordValue):
    """A labelled group inside a `Collapsible`. Discord shows the label and description as plain text."""

    STRUCTURE: ClassVar[Structure] = Structure(layout=("children",))

    label: TextLike
    children: tuple[Node[ContextT], ...]
    description: TextLike | None = None
    expanded: bool = False
    """Whether the item starts open. Each reader can then open and close it without notifying the app."""


@dataclass(frozen=True, slots=True)
class Collapsible[ContextT = object](DiscordNode[ComponentsV2Target, ContextT]):
    """Items that each reader can expand, at the top level or inside a `Panel`.

    Items cannot hold panels or other collapsibles. Routed controls inside one only respond if the
    client's ``on_interaction`` calls `DiscordUIRuntime.dispatch_unmatched_control`.
    """

    STRUCTURE: ClassVar[Structure] = Structure(nested=(("items", "children"),), query=("items",))

    items: tuple[CollapsibleItem[ContextT], ...]


class Fidelity(StrEnum):
    """How much authored content a variant preserves, independently of its position.

    Later variants can still be exact, such as a paginated representation of all
    content. Mark reformatted or omitted content explicitly so planning can rank
    the loss and strict mode can reject it.
    """

    EXACT = "exact"
    """Every authored element survives, in a shape the target renders faithfully."""

    REFORMATTED = "reformatted"
    """Every element survives in a different shape: a table as lines, fields as prose."""

    LOSSY = "lossy"
    """Something the author wrote is not shown at all."""


VARIANT = Position("variant")
"""What a `Correspondence` or `Fidelity` calls everything in one `Variant`."""


@dataclass(frozen=True, slots=True)
class Variant[RenderTargetT = DiscordTarget](DiscordValue):
    """One nonempty representation of a region and the capabilities it requires.

    `nodes` are spliced into the parent, so a variant can produce several rows
    without adding a container. `fidelity` defaults to `EXACT`; authors must mark
    alternatives that reformat or discard content. Shared composition uses
    ``contract`` for specific losses and ``correspondence`` when source identities
    cannot be matched structurally. A lossy rung needs that explicit contract.
    """

    STRUCTURE: ClassVar[Structure] = Structure(layout=("nodes",))

    nodes: tuple[Node, ...]
    requires: frozenset[str] = frozenset()
    fidelity: Fidelity = Fidelity.EXACT
    contract: PresentationFidelity | None = field(default=None, kw_only=True)
    correspondence: tuple[Correspondence, ...] = field(default=(), kw_only=True)

    def __post_init__(self) -> None:
        if not self.nodes:
            message = "Variant needs at least one node"
            raise ValueError(message)


@dataclass(frozen=True, slots=True)
class Variants[RenderTargetT = DiscordTarget](DiscordNode[RenderTargetT]):
    """Ordered representations the planner can choose to fit one region.

    Wrappers such as ``.truncate()`` shorten text; variants can also change component
    structure, such as replacing a button panel with a select. Unsupported
    variants are removed before budget search. ``content`` supplies canonical
    semantics when the first rung is not an appropriate source. ``key`` gives
    the group stable identity; otherwise identity follows its position.

    Position expresses preference, while `Fidelity` describes loss. Priority
    applies across the document: losing lower-priority content is cheaper.
    Among equally eligible ladders, stepping proceeds breadth-first. A nested
    ladder participates only while its parent's chosen variant exposes it.

    The planner measures candidate choices together with text degradation. Its
    search is bounded, so exhausting the search budget can select the best fit
    found rather than the best possible combination; the plan reports this.
    """

    STRUCTURE: ClassVar[Structure] = Structure(
        layout=("content",), nested=(("variants", "nodes"),), query=("variants",)
    )

    variants: tuple[Variant[Any], ...]
    priority: int = 0
    content: Renderable[Any] | None = field(default=None, kw_only=True)
    key: str | None = field(default=None, kw_only=True)

    def __post_init__(self) -> None:
        if not self.variants:
            message = "Variants needs at least one variant"
            raise ValueError(message)

    @classmethod
    @overload
    def of[FirstT, SecondT](
        cls,
        first: Renderable[FirstT] | Variant[FirstT],
        second: Renderable[SecondT] | Variant[SecondT],
        /,
        *,
        priority: int = 0,
    ) -> Variants[FirstT | SecondT]: ...

    @classmethod
    @overload
    def of[FirstT, SecondT, ThirdT](
        cls,
        first: Renderable[FirstT] | Variant[FirstT],
        second: Renderable[SecondT] | Variant[SecondT],
        third: Renderable[ThirdT] | Variant[ThirdT],
        /,
        *,
        priority: int = 0,
    ) -> Variants[FirstT | SecondT | ThirdT]: ...

    @classmethod
    @overload
    def of[FirstT, SecondT, ThirdT, FourthT](
        cls,
        first: Renderable[FirstT] | Variant[FirstT],
        second: Renderable[SecondT] | Variant[SecondT],
        third: Renderable[ThirdT] | Variant[ThirdT],
        fourth: Renderable[FourthT] | Variant[FourthT],
        /,
        *,
        priority: int = 0,
    ) -> Variants[FirstT | SecondT | ThirdT | FourthT]: ...

    @classmethod
    @overload
    def of[FirstT, SecondT, ThirdT, FourthT, FifthT](
        cls,
        first: Renderable[FirstT] | Variant[FirstT],
        second: Renderable[SecondT] | Variant[SecondT],
        third: Renderable[ThirdT] | Variant[ThirdT],
        fourth: Renderable[FourthT] | Variant[FourthT],
        fifth: Renderable[FifthT] | Variant[FifthT],
        /,
        *,
        priority: int = 0,
    ) -> Variants[FirstT | SecondT | ThirdT | FourthT | FifthT]: ...

    @classmethod
    @overload
    def of(cls, *rungs: Renderable[Any] | Variant[Any], priority: int = 0) -> Variants[Any]: ...

    @classmethod
    def of(cls, *rungs: Renderable[Any] | Variant[Any], priority: int = 0) -> Variants[Any]:
        """Build a ladder from bare nodes, wrapping each in an exact, capability-free Variant."""
        return cls(
            tuple(rung if isinstance(rung, Variant) else Variant((cast(Node, rung),)) for rung in rungs),
            priority,
        )


type Node[ContextT = object] = (
    Text
    | Heading
    | Footer
    | Code
    | Lines
    | Time
    | ZonedTime
    | File
    | Sep
    | Row[ContextT]
    | ControlGroup[ContextT]
    | Button[ContextT]
    | LinkButton
    | SelectMenu[ContextT]
    | EntitySelect[ContextT]
    | RoutedSelect
    | RoutedButton
    | PremiumButton
    | OverflowMenu[ContextT]
    | Thumbnail
    | Gallery
    | MediaCollection
    | Section[ContextT]
    | Panel[ContextT]
    | Collapsible[ContextT]
    | RawItem
    | Boundary[Any, ContextT]
    | Card
    | Content
    | _ExtensionNode[DiscordTarget]
    | Variants
    | Wrapper[Any, ContextT]
)
"""A native node, possibly wrapped in an adaptation such as ``Text(...).truncate()``."""


def as_nodes(rendered: Node | Sequence[Node]) -> list[Node]:
    """Normalize a render result — one node or a sequence of them — to a list."""
    return list(rendered) if isinstance(rendered, Sequence) else [rendered]
