"""Discord components that discord.py 2.7 cannot build. Replace each with its `discord.ui` class once one exists.

discord.py also drops unknown components when it parses a message, so `Message.components` and
`LayoutView.from_message` omit a collapsible and everything inside it.
"""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Any, override

import discord
from discord.enums import try_enum
from squid_ui.ext.discord.media import ThumbnailSize


class SizedThumbnail(discord.ui.Thumbnail[Any]):
    """A thumbnail with Discord's `size` field."""

    def __init__(
        self,
        media: str,
        *,
        description: str | None = None,
        spoiler: bool = False,
        size: ThumbnailSize = ThumbnailSize.LARGE_RESPONSIVE,
    ) -> None:
        super().__init__(media, description=description, spoiler=spoiler)
        self.size = size

    @override
    def to_component_dict(self) -> dict[str, Any]:
        payload = super().to_component_dict()
        if self.size is not ThumbnailSize.LARGE_RESPONSIVE:
            payload["size"] = self.size.value
        return payload


@dataclass(frozen=True, slots=True)
class CollapsibleItem:
    """One labelled group inside a `Collapsible`."""

    label: str
    children: tuple[discord.ui.Item[Any], ...]
    description: str | None = None
    expanded: bool = False


class Collapsible(discord.ui.Item[Any]):
    """Groups of components that each reader can expand or collapse without an interaction."""

    COMPONENT_TYPE = 24

    def __init__(self, items: Sequence[CollapsibleItem]) -> None:
        super().__init__()
        self.items = tuple(items)
        for child in self.children:
            child._parent = self

    @property
    def children(self) -> list[discord.ui.Item[Any]]:
        """The direct children of every item, in display order."""
        return [child for item in self.items for child in item.children]

    def walk_children(self) -> Iterator[discord.ui.Item[Any]]:
        """Yield every descendant depth first, so discord.py can register nested controls."""
        for child in self.children:
            yield child
            if child._has_children():
                yield from child.walk_children()  # type: ignore[attr-defined]

    @property
    @override
    def type(self) -> discord.ComponentType:
        return try_enum(discord.ComponentType, self.COMPONENT_TYPE)

    @property
    @override
    def width(self) -> int:
        return 5

    @property
    @override
    def _total_count(self) -> int:
        # Discord counts the collapsible and its descendants, but not the items.
        return 1 + sum(1 for _ in self.walk_children())

    @override
    def _has_children(self) -> bool:
        return True

    @override
    def _is_v2(self) -> bool:
        return True

    @override
    def _update_view(self, view: Any) -> None:
        super()._update_view(view)
        for child in self.children:
            child._update_view(view)

    @override
    def to_component_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "type": self.COMPONENT_TYPE,
            "items": [
                {
                    "label": item.label,
                    **({} if item.description is None else {"description": item.description}),
                    "expanded": item.expanded,
                    "components": [child.to_component_dict() for child in item.children],
                }
                for item in self.items
            ],
        }
        if self.id is not None:
            payload["id"] = self.id
        return payload
