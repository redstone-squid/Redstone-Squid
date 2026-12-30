"""Name the command or control behind a Discord request, for error reports."""

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Self, override

import discord

from squid_ui.ext.discord import Request


def _walk(components: Any) -> Iterator[Any]:
    for component in components:
        yield component
        yield from _walk(getattr(component, "children", ()))
        if (accessory := getattr(component, "accessory", None)) is not None:
            yield accessory


@dataclass(frozen=True, slots=True)
class PressedControl:
    """A button or menu as its reader saw it."""

    label: str
    choices: tuple[str, ...] = ()
    """Labels of the chosen menu options. Picked users, roles and channels are left out."""

    @classmethod
    def from_interaction(cls, interaction: discord.Interaction[Any] | None) -> Self | None:
        """Find the pressed control in its message, or return None if there is none."""
        # Structural request sources, such as test doubles, can lack the raw payload.
        data: Any = getattr(interaction, "data", None) or {}
        custom_id, values = data.get("custom_id"), data.get("values", ())
        if interaction is None or interaction.message is None or custom_id is None:
            return None
        for component in _walk(interaction.message.components):
            if getattr(component, "custom_id", None) != custom_id:
                continue
            if isinstance(component, discord.SelectMenu):
                choices = tuple(option.label for option in component.options if option.value in values)
                return cls(component.placeholder or "", choices)
            if isinstance(component, discord.Button):
                return cls(component.label or str(component.emoji or ""))
        return None

    @override
    def __str__(self) -> str:
        return " → ".join(part for part in (self.label, ", ".join(self.choices)) if part)


@dataclass(frozen=True, slots=True)
class Trigger:
    """What a reader did to start the work that failed."""

    surface: str
    origin: str
    control: PressedControl | None = None

    @classmethod
    def from_request(cls, request: Request[Any], source: str) -> Self:
        """Name the control on a screen, the persistent route or the command.

        `source` is the one the UI error policy reports, such as `action:save`.
        """
        control = PressedControl.from_interaction(request.interaction)
        if source == "command":
            command = request.command
            return cls("command_operation", command.qualified_name if command is not None else "unknown command")
        name = source.removeprefix("action:").removeprefix("ui:")
        if request.root is not None:
            name = f"{type(request.root.component).__name__} > {name}"
        return cls("component", name, control)
