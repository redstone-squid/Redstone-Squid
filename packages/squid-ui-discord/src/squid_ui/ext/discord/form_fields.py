"""Discord-specific form declarations and their submission value contracts."""

from dataclasses import dataclass
from typing import ClassVar, Literal, cast, override

import discord
from squid_ui.content.entity import EntityKind, EntityRef, EntityType
from squid_ui.content.text import TextLike
from squid_ui.ext.discord.capabilities import DiscordCapability
from squid_ui.ext.discord.entities import entity_ref
from squid_ui.interactions.forms import ChoiceOption, ExtensionField, FormValueError, MultiChoiceField, UploadedFile


@dataclass(frozen=True, slots=True)
class EntityField[RequiredT: (Literal[True], Literal[False]) = Literal[True]](ExtensionField[object, RequiredT]):
    """A Discord user, role, channel, or mentionable picker."""

    entity_type: EntityType = EntityType.USER
    channel_types: tuple[discord.ChannelType, ...] = ()
    minimum: int = 1
    maximum: int = 1
    placeholder: TextLike | None = None
    capability: ClassVar[str] = DiscordCapability.FORMS_ENTITY

    @override
    def parse(self, raw: object) -> object | None:
        values = tuple(raw) if isinstance(raw, list | tuple) else (() if raw is None else (raw,))
        if not values:
            if self.required:
                raise FormValueError(self.chrome.form_required)
            return None if self.maximum == 1 else ()
        if len(values) < self.minimum:
            raise FormValueError(self.chrome.form_selection_minimum(self.minimum))
        if len(values) > self.maximum:
            raise FormValueError(self.chrome.form_selection_maximum(self.maximum))
        return values[0] if self.maximum == 1 else values

    @override
    def format(self, value: object) -> tuple[str, ...]:
        """Keep entity kinds across retries. A bare ID needs an unambiguous picker family."""
        values = value if isinstance(value, list | tuple) else (() if value is None else (value,))
        selected: list[str] = []
        for item in values:
            if isinstance(item, EntityRef):
                ref = item
            elif isinstance(item, int) and self.entity_type is not EntityType.MENTIONABLE:
                ref = EntityRef(EntityKind(self.entity_type.value), item)
            else:
                try:
                    ref = entity_ref(item)
                except TypeError:
                    continue
            if self.entity_type.supports(ref.kind) and isinstance(ref.id, int):
                selected.append(ref.encode())
        return tuple(selected)


@dataclass(frozen=True, slots=True)
class FileField[RequiredT: (Literal[True], Literal[False]) = Literal[True]](ExtensionField[object, RequiredT]):
    """Modal uploads represented as metadata and lazily readable file contents.

    Parsing checks attachment counts. It does not download the bytes; callers explicitly
    read each returned UploadedFile when needed.
    """

    minimum: int = 1
    maximum: int = 1
    capability: ClassVar[str] = DiscordCapability.FORMS_FILE

    @override
    def parse(self, raw: object) -> UploadedFile | tuple[UploadedFile, ...] | None:
        values = tuple(raw) if isinstance(raw, list | tuple) else (() if raw is None else (raw,))
        if not values:
            if self.required:
                message = "This field is required."
                raise FormValueError(message)
            return None if self.maximum == 1 else ()
        if len(values) < self.minimum:
            message = f"Upload at least {self.minimum} files."
            raise FormValueError(message)
        if len(values) > self.maximum:
            message = f"Upload no more than {self.maximum} files."
            raise FormValueError(message)
        if not all(isinstance(value, UploadedFile) for value in values):
            message = "Discord file adapter submitted a non-upload value"
            raise TypeError(message)
        # Established by the `all(...)` above; neither checker narrows a tuple through it.
        uploads = cast(tuple[UploadedFile, ...], values)
        return uploads[0] if self.maximum == 1 else uploads


@dataclass(frozen=True, slots=True)
class CheckboxGroupField[ValueT, RequiredT: (Literal[True], Literal[False]) = Literal[True]](
    ExtensionField[tuple[ValueT, ...], RequiredT]
):
    """A Discord-native group of typed checkbox choices."""

    options: tuple[ChoiceOption[ValueT], ...] = ()
    minimum: int = 0
    maximum: int | None = None
    capability: ClassVar[str] = DiscordCapability.FORMS_CHECKBOX_GROUP

    def __post_init__(self) -> None:
        self._portable_field()

    @override
    def parse(self, raw: object) -> tuple[ValueT, ...]:
        """Parse selected keys with the portable multi-choice contract."""
        return self._portable_field().parse(raw)

    @override
    def format(self, value: object) -> tuple[str, ...]:
        """Format a prefill with the portable multi-choice contract."""
        return self._portable_field().format(value)

    @override
    def format_attempted(self, raw: object) -> tuple[str, ...]:
        return self._portable_field().format_attempted(raw)

    def _portable_field(self) -> MultiChoiceField[ValueT, RequiredT]:
        """Build the portable value contract behind this native presentation."""
        return MultiChoiceField(
            label=self.label,
            key=self.key,
            description=self.description,
            required=self.required,
            default=self.default,
            options=self.options,
            minimum=self.minimum,
            maximum=self.maximum,
        )
