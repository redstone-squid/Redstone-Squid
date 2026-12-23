"""Discord components that discord.py 2.7 cannot build. Replace each with its `discord.ui` class once one exists.

discord.py also drops unknown components when it parses a message, so `Message.components` and
`LayoutView.from_message` omit a collapsible or overflow menu and everything inside it.
"""

from collections.abc import Generator, Iterator, Sequence
from dataclasses import dataclass
from typing import Any, override

import discord
from discord.enums import try_enum
from squid_ui.ext.discord.media import ThumbnailSize


def discord_py_finds(message: discord.Message, component_type: int, custom_id: str) -> bool:
    """Whether discord.py's dynamic item dispatch can find a pressed control in its message.

    It looks the control up in the parsed message, so it misses controls inside a component it
    does not know. An unknown section accessory also raises for every control after it.
    """
    if not message.flags.components_v2:
        return True
    try:
        return any(
            item.type.value == component_type and getattr(item, "custom_id", None) == custom_id
            for item in discord.ui.LayoutView.from_message(message, timeout=None).walk_children()
        )
    except NotImplementedError:
        return False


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


class ActionRow(discord.ui.ActionRow[Any]):
    """A row that also registers and counts the items of an overflow menu."""

    @override
    def walk_children(self) -> Generator[discord.ui.Item[Any]]:
        for child in self.children:
            yield child
            if isinstance(child, OverflowMenu):
                yield from child.children

    @property
    @override
    def _total_count(self) -> int:
        return 1 + sum(child._total_count for child in self.children)

    @override
    def _update_view(self, view: Any) -> None:
        self._view = view
        for child in self.children:
            child._update_view(view)


class Section(discord.ui.Section[Any]):
    """A section that also registers and counts the items of an overflow menu beside it."""

    @override
    def walk_children(self) -> Generator[discord.ui.Item[Any]]:
        yield from super().walk_children()
        if isinstance(self.accessory, OverflowMenu):
            yield from self.accessory.children

    @property
    @override
    def _total_count(self) -> int:
        return 1 + len(self.children) + self.accessory._total_count

    @override
    def _update_view(self, view: Any) -> None:
        super()._update_view(view)
        self.accessory._update_view(view)


class OverflowItem(discord.ui.Item[Any]):
    """A button drawn as one line of an `OverflowMenu`. Pressing it runs the button's callback."""

    COMPONENT_TYPE = 26

    def __init__(self, button: discord.ui.Button[Any], description: str | None = None) -> None:
        super().__init__()
        self.button = button
        self.description = description

    @property
    def label(self) -> str | None:
        return self.button.label

    @property
    def custom_id(self) -> str | None:
        return self.button.custom_id

    @property
    def url(self) -> str | None:
        return self.button.url

    @property
    def disabled(self) -> bool:
        return self.button.disabled

    @disabled.setter
    def disabled(self, value: bool) -> None:
        self.button.disabled = value

    @property
    @override
    def type(self) -> discord.ComponentType:
        return try_enum(discord.ComponentType, self.COMPONENT_TYPE)

    @override
    def is_dispatchable(self) -> bool:
        return self.button.is_dispatchable()

    @override
    async def callback(self, interaction: discord.Interaction[Any]) -> Any:
        return await self.button.callback(interaction)

    @override
    def to_component_dict(self) -> dict[str, Any]:
        style = 3 if self.url is not None else 2 if self.button.style is discord.ButtonStyle.danger else 1
        payload = {**self.button.to_component_dict(), "type": self.COMPONENT_TYPE, "style": style}
        if self.description is not None:
            payload["description"] = self.description
        return payload


@dataclass(frozen=True, slots=True)
class OverflowGroup:
    """Items of an `OverflowMenu` shown together under an optional title."""

    items: tuple[OverflowItem, ...]
    label: str | None = None


class OverflowMenu(discord.ui.Item[Any]):
    """A button that opens a list of actions."""

    COMPONENT_TYPE = 25

    def __init__(self, groups: Sequence[OverflowGroup]) -> None:
        super().__init__()
        self.groups = tuple(groups)
        for child in self.children:
            child._parent = self

    @property
    def children(self) -> list[OverflowItem]:
        """The items of every group, in display order."""
        return [item for group in self.groups for item in group.items]

    @property
    def outline(self) -> list[tuple[str | None, list[tuple[str | None, str | None]]]]:
        """The text `V2Limits.overflow_problems` checks."""
        return [(group.label, [(item.label, item.description) for item in group.items]) for group in self.groups]

    @property
    @override
    def type(self) -> discord.ComponentType:
        return try_enum(discord.ComponentType, self.COMPONENT_TYPE)

    @property
    @override
    def _total_count(self) -> int:
        return 1 + len(self.children)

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
            "groups": [
                {
                    **({} if group.label is None else {"label": group.label}),
                    "components": [item.to_component_dict() for item in group.items],
                }
                for group in self.groups
            ],
        }
        if self.id is not None:
            payload["id"] = self.id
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


class ColorPicker(discord.ui.Item[Any]):
    """A color input for a modal label. ``value`` starts as the default and is None when left empty."""

    COMPONENT_TYPE = 28

    def __init__(self, *, custom_id: str, required: bool = True, default: int | None = None) -> None:
        super().__init__()
        self.custom_id = custom_id
        self.required = required
        self.default = default
        self.value = default

    @property
    @override
    def type(self) -> discord.ComponentType:
        return try_enum(discord.ComponentType, self.COMPONENT_TYPE)

    @override
    def _refresh_state(self, interaction: discord.Interaction[Any], data: dict[str, Any]) -> None:
        self.value = data.get("value")

    @override
    def to_component_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "type": self.COMPONENT_TYPE,
            "custom_id": self.custom_id,
            "required": self.required,
        }
        if self.default is not None:
            payload["default"] = self.default
        if self.id is not None:
            payload["id"] = self.id
        return payload
