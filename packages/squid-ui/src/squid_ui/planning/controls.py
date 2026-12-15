"""Resolved control choices shared by target composition backends."""

from dataclasses import dataclass
from typing import Annotated

from pydantic import Field

from squid_ui.authoring import semantic as sem
from squid_ui.authoring.semantic import Emphasis
from squid_ui.content.emoji import Emoji
from squid_ui.content.entity import ConversationType, EntityRef, EntityType
from squid_ui.palette import ActionStyle, Role, Tone
from squid_ui.scene.model import ActionMode


@dataclass(frozen=True, slots=True)
class Option:
    label: str
    value: str
    description: str | None = None
    default: Annotated[bool, Field(strict=True)] = False
    emoji: Emoji | None = None


@dataclass(frozen=True, slots=True)
class Action:
    """Dispatch to the mounted binding registered under ``key``."""

    key: str
    mode: ActionMode = ActionMode.EXCLUSIVE


@dataclass(frozen=True, slots=True)
class Route:
    """Dispatch through a host route, which survives restarts without a mounted callback."""

    route_id: str


@dataclass(frozen=True, slots=True)
class Url:
    """Open a link instead of dispatching anything."""

    url: str


type Destination = Action | Route | Url
"""Where a resolved control's press or selection goes."""


@dataclass(frozen=True, slots=True)
class Select:
    options: tuple[Option, ...]
    destination: Action | Route
    placeholder: str | None = None
    min_values: Annotated[int, Field(ge=0, strict=True)] = 1
    max_values: Annotated[int, Field(ge=0, strict=True)] = 1
    disabled: Annotated[bool, Field(strict=True)] = False

    def problems(self) -> tuple[str, ...]:
        """Rules every target's menu must meet, independent of its native limits."""
        problems: list[str] = []
        if not self.options:
            problems.append("select needs an option")
        if not 0 <= self.min_values <= self.max_values <= len(self.options):
            problems.append("select cardinality")
        if sum(option.default for option in self.options) > self.max_values:
            problems.append("select default count")
        if any(not option.label or not option.value for option in self.options):
            problems.append("select option needs a label and a value")
        return tuple(problems)


@dataclass(frozen=True, slots=True)
class EntitySelect:
    entity_type: EntityType
    action: str
    placeholder: str | None = None
    default_values: tuple[EntityRef, ...] = ()
    conversation_types: tuple[ConversationType, ...] = ()
    min_values: Annotated[int, Field(ge=0, strict=True)] = 1
    max_values: Annotated[int, Field(ge=0, strict=True)] = 1
    disabled: Annotated[bool, Field(strict=True)] = False
    mode: ActionMode = ActionMode.EXCLUSIVE

    def problems(self) -> tuple[str, ...]:
        """Rules every target's entity picker must meet, independent of its native limits."""
        problems: list[str] = []
        if not 0 <= self.min_values <= self.max_values or self.max_values < 1:
            problems.append("entity select cardinality")
        if len(self.default_values) > self.max_values:
            problems.append("entity select default count")
        if any(not self.entity_type.supports(value.kind) for value in self.default_values):
            problems.append("entity select default kind")
        return tuple(problems)


def unavailable_command(item: object) -> bool:
    """Whether a disabled button can be omitted without losing a displayed value."""
    return isinstance(item, sem.Action | sem.RoutedAction | sem.FormTrigger) and not item.available


def button_style(tone: Tone | Role, emphasis: Emphasis) -> ActionStyle:
    return {
        Tone.SUCCESS: ActionStyle.SUCCESS,
        Tone.DANGER: ActionStyle.DANGER,
        Tone.INFO: ActionStyle.PRIMARY,
    }.get(tone.base, ActionStyle.PRIMARY if emphasis is Emphasis.STRONG else ActionStyle.SECONDARY)
