"""Factories for exact Discord Components V2 layouts."""

from typing import Literal, cast

from squid_ui.authoring.semantic import omitted
from squid_ui.content.assets import Asset
from squid_ui.content.text import Text as TextExpression
from squid_ui.content.text import TextLike
from squid_ui.ext.discord._factories import (
    Conditional,
    button,
    check_content,
    code,
    controls,
    entity_select,
    footer,
    heading,
    lines,
    link_button,
    option,
    premium_button,
    routed_button,
    routed_select,
    row,
    select,
    text,
)
from squid_ui.ext.discord.media import ThumbnailSize
from squid_ui.ext.discord.primitives.nodes import (
    Button,
    Collapsible,
    CollapsibleItem,
    File,
    Footer,
    Gallery,
    GalleryItem,
    Heading,
    LinkButton,
    MediaCollection,
    Node,
    OverflowGroup,
    OverflowItem,
    OverflowMenu,
    Panel,
    PremiumButton,
    RawItem,
    RoutedButton,
    Section,
    Sep,
    Text,
    Thumbnail,
)
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.palette import Color
from squid_ui.target_types import Renderable

type Child[ContextT = object] = Renderable[ComponentsV2Target, ContextT] | TextLike | Literal[False] | None
type OverflowEntry[ContextT = object] = OverflowItem[ContextT] | Button[ContextT] | RoutedButton | LinkButton
type SectionText = Text | Heading | Footer | TextLike | Literal[False] | None


def file(asset: Asset, *, spoiler: bool = False) -> File:
    """Reference an asset in a visible file component.

    Include the Asset separately in the enclosing document's assets; this node retains
    its key and metadata, not its bytes or stream.
    """
    return File(asset.key, asset.name, asset.media_type, spoiler)


def separator(*, large: bool = False, visible: bool = True) -> Sep:
    """Build an exact Components V2 separator."""
    return Sep(large, visible)


def thumbnail(
    url: str,
    *,
    description: TextLike | None = None,
    spoiler: bool = False,
    size: ThumbnailSize = ThumbnailSize.LARGE_RESPONSIVE,
) -> Thumbnail:
    """Build an exact section thumbnail."""
    description = None if description is None else TextExpression(description)
    return Thumbnail(url, description, spoiler, size)


def gallery_item(url: str, *, description: TextLike | None = None, spoiler: bool = False) -> GalleryItem:
    """Build one exact gallery item."""
    description = None if description is None else TextExpression(description)
    return GalleryItem(url, description, spoiler)


def gallery(*items: str | GalleryItem) -> Gallery:
    """Build one exact target gallery."""
    return Gallery(items)


def media(*items: str | GalleryItem) -> MediaCollection:
    """Build media that may be arranged across valid galleries."""
    return MediaCollection(items)


def section[ContextT = object](
    *texts: SectionText,
    accessory: (
        Thumbnail | LinkButton | PremiumButton | Button[ContextT] | RoutedButton | OverflowMenu[ContextT] | RawItem
    ),
) -> Section[ContextT]:
    """Build exact text beside a Discord section accessory."""
    normalized: list[Text | Heading | Footer] = []
    for index, value in enumerate(texts):
        if omitted(value):
            continue
        check_content(value, index)
        normalized.append(value if isinstance(value, Text | Heading | Footer) else text(value))
    return Section(tuple(normalized), accessory)


def _nodes[ContextT](children: tuple[Child[ContextT], ...]) -> tuple[Node[ContextT], ...]:
    """Drop omitted children and turn bare text into nodes."""
    normalized: list[Node[ContextT]] = []
    for index, child in enumerate(children):
        if omitted(child):
            continue
        check_content(child, index)
        if isinstance(child, Renderable):
            normalized.append(cast(Node[ContextT], child))
        else:
            normalized.append(text(child))
    return tuple(normalized)


def panel[ContextT = object](
    *children: Child[ContextT], accent: Color | None = None, spoiler: bool = False
) -> Panel[ContextT]:
    """Build an exact Components V2 container with normalized children."""
    return Panel(_nodes(children), accent, spoiler)


def overflow_item[ContextT = object](
    control: Button[ContextT] | RoutedButton | LinkButton, *, description: TextLike | None = None
) -> OverflowItem[ContextT]:
    """Describe one action of an `overflow_menu`."""
    return OverflowItem(control, None if description is None else TextExpression(description))


def overflow_group[ContextT = object](
    *items: Conditional[OverflowEntry[ContextT]], label: TextLike | None = None
) -> OverflowGroup[ContextT]:
    """Set some actions of an `overflow_menu` apart, with an optional title."""
    entries = (item for item in items if item is not None and item is not False)
    return OverflowGroup(
        tuple(item if isinstance(item, OverflowItem) else OverflowItem(item) for item in entries),
        None if label is None else TextExpression(label),
    )


def overflow_menu[ContextT = object](
    *entries: Conditional[OverflowEntry[ContextT] | OverflowGroup[ContextT]],
) -> OverflowMenu[ContextT]:
    """Build a menu of actions behind one button. Adjacent actions outside a group share an untitled one."""
    groups: list[OverflowGroup[ContextT]] = []
    loose: list[OverflowEntry[ContextT]] = []
    for entry in (*entries, None):
        if loose and (entry is None or isinstance(entry, OverflowGroup)):
            groups.append(overflow_group(*loose))
            loose = []
        if isinstance(entry, OverflowGroup):
            groups.append(entry)
        elif entry is not None and entry is not False:
            loose.append(entry)
    return OverflowMenu(tuple(groups))


def collapsible_item[ContextT = object](
    label: TextLike,
    *children: Child[ContextT],
    description: TextLike | None = None,
    expanded: bool = False,
) -> CollapsibleItem[ContextT]:
    """Build one labelled group for `collapsible`."""
    description = None if description is None else TextExpression(description)
    return CollapsibleItem(TextExpression(label), _nodes(children), description, expanded)


def collapsible[ContextT = object](
    *items: CollapsibleItem[ContextT] | Literal[False] | None,
) -> Collapsible[ContextT]:
    """Build groups that each reader can expand or collapse for themselves."""
    return Collapsible(tuple(item for item in items if isinstance(item, CollapsibleItem)))


__all__ = [
    "ThumbnailSize",
    "button",
    "code",
    "collapsible",
    "collapsible_item",
    "controls",
    "entity_select",
    "file",
    "footer",
    "gallery",
    "gallery_item",
    "heading",
    "lines",
    "link_button",
    "media",
    "option",
    "overflow_group",
    "overflow_item",
    "overflow_menu",
    "panel",
    "premium_button",
    "routed_button",
    "routed_select",
    "row",
    "section",
    "select",
    "separator",
    "text",
    "thumbnail",
]
