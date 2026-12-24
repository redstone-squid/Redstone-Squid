"""Resolved Discord scene vocabulary."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, ClassVar

from pydantic import AfterValidator, Field

from squid_i18n.text import unix_seconds
from squid_ui.content.emoji import Emoji
from squid_ui.content.entity import ConversationType, EntityRef, EntityType
from squid_ui.content.temporal import ZonedDateTime, timezone_from_name
from squid_ui.content.text import Markup
from squid_ui.ext.discord.media import ThumbnailSize
from squid_ui.palette import ActionStyle, Color
from squid_ui.scene.model import ActionMode, AssetText, Body, JsonValue, SceneNode, SceneValue


@dataclass(frozen=True, slots=True)
class Text(SceneNode):
    KIND: ClassVar[str] = "text"

    content: str
    markup: Markup = Markup.PLAIN


def _aware_instant(value: str) -> str:
    if datetime.fromisoformat(value).utcoffset() is None:
        message = "scene timestamps require an aware ISO-8601 datetime"
        raise ValueError(message)
    return value


def _timezone_name(value: str) -> str:
    timezone_from_name(value)
    return value


_Instant = Annotated[str, Field(json_schema_extra={"format": "date-time"}), AfterValidator(_aware_instant)]


class Time(SceneValue):
    """An ISO-8601 instant and a target timestamp style, with an optional text prefix."""

    KIND: ClassVar[str] = "time"

    instant: _Instant
    style: str = Field(pattern=r"^(?:t|T|d|D|f|F|s|S|R)$")
    prefix: str | None = None

    @property
    def display(self) -> str:
        return f"<t:{unix_seconds(datetime.fromisoformat(self.instant))}:{self.style}>"


class ZonedTime(SceneValue):
    KIND: ClassVar[str] = "zoned_time"

    instant: _Instant
    timezone: Annotated[str, Field(min_length=1), AfterValidator(_timezone_name)]
    prefix: str | None = None

    @property
    def display(self) -> str:
        return ZonedDateTime(datetime.fromisoformat(self.instant), self.timezone).isoformat()


class File(SceneValue):
    """A visible file reference; bytes are supplied separately under `asset_key`."""

    KIND: ClassVar[str] = "file"

    asset_key: AssetText
    name: AssetText
    media_type: AssetText
    spoiler: bool = Field(default=False, strict=True)


class Separator(SceneValue):
    KIND: ClassVar[str] = "separator"

    large: bool = Field(default=False, strict=True)
    visible: bool = Field(default=True, strict=True)


@dataclass(frozen=True, slots=True)
class Link(SceneNode):
    KIND: ClassVar[str] = "link"

    label: str | None
    url: Annotated[str, Field(max_length=512)]
    emoji: Emoji | None = None
    disabled: Annotated[bool, Field(strict=True)] = False


class PremiumButton(SceneValue):
    KIND: ClassVar[str] = "premium_button"

    sku_id: int = Field(ge=1, strict=True)


@dataclass(frozen=True, slots=True)
class Button(SceneNode):
    """A resolved button whose action key identifies a process-local binding."""

    KIND: ClassVar[str] = "button"

    label: str | None
    action: str
    style: ActionStyle = ActionStyle.SECONDARY
    emoji: Emoji | None = None
    disabled: Annotated[bool, Field(strict=True)] = False
    mode: ActionMode = ActionMode.EXCLUSIVE


@dataclass(frozen=True, slots=True)
class RoutedButton(SceneNode):
    """A button carrying a durable route ID instead of a process-local handler.

    Hosts dispatch the route without a live UI session; the codec preserves the
    identifier but does not check whether a host has registered it.
    """

    KIND: ClassVar[str] = "routed_button"

    label: str | None
    route_id: Annotated[str, Field(max_length=100)]
    style: ActionStyle = ActionStyle.SECONDARY
    emoji: Emoji | None = None
    disabled: Annotated[bool, Field(strict=True)] = False


@dataclass(frozen=True, slots=True)
class Option(SceneNode):
    label: str
    value: str
    description: str | None = None
    default: Annotated[bool, Field(strict=True)] = False
    emoji: Emoji | None = None


@dataclass(frozen=True, slots=True)
class Select(SceneNode):
    DISPLAY_FIELDS: ClassVar[tuple[str, ...]] = ("options",)

    KIND: ClassVar[str] = "select"

    options: tuple[Option, ...]
    action: str
    placeholder: str | None = None
    min_values: Annotated[int, Field(ge=0, strict=True)] = 1
    max_values: Annotated[int, Field(ge=0, strict=True)] = 1
    disabled: Annotated[bool, Field(strict=True)] = False
    mode: ActionMode = ActionMode.EXCLUSIVE


@dataclass(frozen=True, slots=True)
class RoutedSelect(SceneNode):
    DISPLAY_FIELDS: ClassVar[tuple[str, ...]] = ("options",)

    KIND: ClassVar[str] = "routed_select"

    options: Annotated[tuple[Option, ...], Field(max_length=25)]
    route_id: Annotated[str, Field(max_length=100)]
    placeholder: str | None = None
    min_values: Annotated[int, Field(ge=0, strict=True)] = 1
    max_values: Annotated[int, Field(ge=0, strict=True)] = 1
    disabled: Annotated[bool, Field(strict=True)] = False


@dataclass(frozen=True, slots=True)
class EntitySelect(SceneNode):
    KIND: ClassVar[str] = "entity_select"

    entity_type: EntityType
    action: str
    placeholder: Annotated[str, Field(max_length=150)] | None = None
    default_values: Annotated[tuple[EntityRef, ...], Field(max_length=25)] = ()
    conversation_types: tuple[ConversationType, ...] = ()
    min_values: Annotated[int, Field(ge=0, le=25, strict=True)] = 1
    max_values: Annotated[int, Field(ge=0, le=25, strict=True)] = 1
    disabled: Annotated[bool, Field(strict=True)] = False
    mode: ActionMode = ActionMode.EXCLUSIVE


@dataclass(frozen=True, slots=True)
class Row(SceneNode):
    DISPLAY_FIELDS: ClassVar[tuple[str, ...]] = ("items",)

    KIND: ClassVar[str] = "row"

    items: tuple[RowItem, ...]


@dataclass(frozen=True, slots=True)
class OverflowItem(SceneNode):
    DISPLAY_FIELDS: ClassVar[tuple[str, ...]] = ("control",)

    control: Button | RoutedButton | Link
    description: str | None = None


@dataclass(frozen=True, slots=True)
class OverflowGroup(SceneNode):
    DISPLAY_FIELDS: ClassVar[tuple[str, ...]] = ("items",)

    items: tuple[OverflowItem, ...]
    label: str | None = None


@dataclass(frozen=True, slots=True)
class OverflowMenu(SceneNode):
    DISPLAY_FIELDS: ClassVar[tuple[str, ...]] = ("groups",)

    KIND: ClassVar[str] = "overflow_menu"

    groups: tuple[OverflowGroup, ...]

    @property
    def outline(self) -> tuple[tuple[str | None, tuple[tuple[str | None, str | None], ...]], ...]:
        """The text `V2Limits.overflow_problems` checks."""
        return tuple(
            (group.label, tuple((item.control.label, item.description) for item in group.items))
            for group in self.groups
        )


@dataclass(frozen=True, slots=True)
class Thumbnail(SceneNode):
    KIND: ClassVar[str] = "thumbnail"

    url: str
    description: str | None = None
    spoiler: Annotated[bool, Field(strict=True)] = False
    size: ThumbnailSize = ThumbnailSize.LARGE_RESPONSIVE


@dataclass(frozen=True, slots=True)
class GalleryItem(SceneNode):
    url: str
    description: str | None = None
    spoiler: Annotated[bool, Field(strict=True)] = False
    asset_name: str | None = None


@dataclass(frozen=True, slots=True)
class Gallery(SceneNode):
    DISPLAY_FIELDS: ClassVar[tuple[str, ...]] = ("items",)

    KIND: ClassVar[str] = "gallery"

    items: tuple[GalleryItem, ...]


@dataclass(frozen=True, slots=True)
class Section(SceneNode):
    DISPLAY_FIELDS: ClassVar[tuple[str, ...]] = ("texts", "accessory")

    KIND: ClassVar[str] = "section"

    texts: tuple[Text, ...]
    accessory: Thumbnail | RowItem


@dataclass(frozen=True, slots=True)
class Panel(SceneNode):
    DISPLAY_FIELDS: ClassVar[tuple[str, ...]] = ("children",)

    KIND: ClassVar[str] = "panel"

    children: tuple[Node, ...]
    accent: Annotated[Color, Field(ge=0, le=0xFFFFFF, strict=True)] | None = None
    spoiler: Annotated[bool, Field(strict=True)] = False


@dataclass(frozen=True, slots=True)
class CollapsibleItem(SceneNode):
    DISPLAY_FIELDS: ClassVar[tuple[str, ...]] = ("children",)

    label: str
    children: tuple[Node, ...]
    description: str | None = None
    expanded: Annotated[bool, Field(strict=True)] = False


@dataclass(frozen=True, slots=True)
class Collapsible(SceneNode):
    DISPLAY_FIELDS: ClassVar[tuple[str, ...]] = ("items",)

    KIND: ClassVar[str] = "collapsible"

    items: tuple[CollapsibleItem, ...]


@dataclass(frozen=True, slots=True)
class Extension(SceneNode):
    """Versioned target payload prepared by a registered extension adapter."""

    KIND: ClassVar[str] = "extension"

    kind: str
    version: Annotated[int, Field(ge=0, strict=True)]
    payload: Mapping[str, JsonValue]


RowItem = Link | PremiumButton | Button | RoutedButton | OverflowMenu | Extension
"""What a row holds. A plain union, so it also works with `isinstance`."""


type Node = (
    Text
    | Time
    | ZonedTime
    | File
    | Separator
    | Link
    | Button
    | Row
    | Select
    | RoutedSelect
    | EntitySelect
    | RoutedButton
    | PremiumButton
    | OverflowMenu
    | Thumbnail
    | Gallery
    | Section
    | Panel
    | Collapsible
    | Extension
)


@dataclass(frozen=True, slots=True)
class ComponentsV2(Body):
    """A Components V2 message: the component tree is the whole message."""

    DISPLAY_FIELDS: ClassVar[tuple[str, ...]] = ("children",)

    KIND: ClassVar[str] = "components_v2"

    children: tuple[Node, ...] = ()


class EmbedField(SceneValue):
    name: str
    value: str
    inline: bool = Field(default=False, strict=True)


class EmbedAuthor(SceneValue):
    name: str
    url: str | None = None
    icon_url: str | None = None


class EmbedFooter(SceneValue):
    text: str
    icon_url: str | None = None


class EmbedMedia(SceneValue):
    """One embed image or thumbnail. The description is kept even where Discord drops it."""

    url: str
    description: str | None = None
    asset_name: str | None = None


class Embed(SceneValue):
    """One resolved embed after grouping and overflow decisions.

    Only authored properties are represented. Provider details, video metadata,
    and other values Discord derives when unfurling a URL are outside the scene.
    """

    DISPLAY_FIELDS: ClassVar[tuple[str, ...]] = ("author", "fields", "thumbnail", "image", "footer")

    title: str | None = None
    url: str | None = None
    description: str | None = None
    # The planner must be able to inspect an overfull candidate and report a
    # layout violation, so Discord's field count limit is checked there.
    fields: tuple[EmbedField, ...] = ()
    footer: EmbedFooter | None = None
    author: EmbedAuthor | None = None
    colour: Color | None = Field(default=None, strict=True, ge=0, le=0xFFFFFF)
    image: EmbedMedia | None = None
    thumbnail: EmbedMedia | None = None
    timestamp: str | None = None
    """An ISO-8601 instant, or None. Stored as text so the scene stays plain data."""


type Control = Link | PremiumButton | Button | RoutedButton | Select | RoutedSelect | EntitySelect | Extension


@dataclass(frozen=True, slots=True)
class ClassicRow(SceneNode):
    """One classic action row. Row assignment is a planning decision, not a drawing one."""

    DISPLAY_FIELDS: ClassVar[tuple[str, ...]] = ("controls",)

    controls: Annotated[tuple[Control, ...], Field(max_length=5)] = ()


@dataclass(frozen=True, slots=True)
class ClassicMessage(Body):
    """A pre-Components-V2 message: content, embeds, and up to five action rows."""

    DISPLAY_FIELDS: ClassVar[tuple[str, ...]] = ("embeds", "rows")

    KIND: ClassVar[str] = "classic_message"

    content: str | None = None
    embeds: tuple[Embed, ...] = ()
    rows: Annotated[tuple[ClassicRow, ...], Field(max_length=5)] = ()
