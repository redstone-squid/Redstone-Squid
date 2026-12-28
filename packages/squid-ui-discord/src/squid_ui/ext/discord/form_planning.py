"""Choose Discord modal controls and validate them before allocating SDK items.

Plans contain resolved presentation values, not mutable controls or submission handlers.
A renderer can instantiate the same plan repeatedly without sharing interaction state.
"""

from dataclasses import dataclass, replace
from typing import Any, Literal

import discord
from squid_ui.content.emoji import EmojiLike
from squid_ui.content.entity import EntityRef, EntityType
from squid_ui.content.text import NEUTRAL, Localization, Text, TextLike, discord_text, fit_labels, trim
from squid_ui.errors import LayoutInvariantError, LimitViolationError
from squid_ui.ext.discord.form_fields import CheckboxGroupField, EntityField, FileField
from squid_ui.ext.discord.limits import COMPONENT_LIMITS, ComponentLimits
from squid_ui.interactions.forms import (
    BoolField,
    ChoiceField,
    ColorField,
    DateField,
    DateTimeField,
    DurationField,
    FloatField,
    FormField,
    FormSpec,
    FormText,
    FormValueError,
    IntField,
    MultiChoiceField,
    ScaleField,
    TextAreaField,
    TextField,
    TimeField,
    ZonedDateTimeField,
)
from squid_ui.target_types import Capability

FORM_CAPABILITIES = frozenset(
    {
        Capability.FORMS_MODAL,
        EntityField.capability,
        FileField.capability,
        CheckboxGroupField.capability,
    }
)


@dataclass(frozen=True, slots=True)
class TextControl:
    paragraph: bool = False
    default: str | None = None
    placeholder: str | None = None
    minimum: int | None = None
    maximum: int | None = None


@dataclass(frozen=True, slots=True)
class OptionPlan:
    key: str
    label: str
    description: str | None = None
    default: bool = False
    emoji: EmojiLike | None = None


@dataclass(frozen=True, slots=True)
class ChoiceControl:
    kind: Literal["radio", "select", "checkboxes"]
    options: tuple[OptionPlan, ...]
    multiple: bool = False
    minimum: int = 1
    maximum: int = 1


@dataclass(frozen=True, slots=True)
class BooleanControl:
    default: bool


@dataclass(frozen=True, slots=True)
class ColorControl:
    default: int | None


@dataclass(frozen=True, slots=True)
class EntityControl:
    channel_types: tuple[discord.ChannelType, ...]
    entity_type: EntityType
    defaults: tuple[EntityRef, ...]
    placeholder: str | None
    minimum: int
    maximum: int


@dataclass(frozen=True, slots=True)
class FileControl:
    minimum: int
    maximum: int


type FormControl = TextControl | ChoiceControl | BooleanControl | ColorControl | EntityControl | FileControl


@dataclass(frozen=True, slots=True)
class FieldPlan:
    key: str
    label: str
    description: str | None
    required: bool
    control: FormControl


@dataclass(frozen=True, slots=True)
class StaticTextPlan:
    content: str


@dataclass(frozen=True, slots=True)
class DiscordFormPlan:
    """A resolved modal and its input environment, retained for safe presentation reuse."""

    spec: FormSpec
    localization: Localization
    limits: ComponentLimits
    strict: bool
    title: str
    items: tuple[FieldPlan | StaticTextPlan, ...]
    interventions: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()


class _Planner:
    def __init__(self, localization: Localization, limits: ComponentLimits) -> None:
        self.localization = localization
        self.limits = limits
        self.interventions: list[str] = []
        self.warnings: list[str] = []

    def text(self, value: TextLike, maximum: int, path: str, *, display: bool = False) -> str:
        document = Text(value).document(self.localization)
        resolved = discord_text(document) if display else document.plain()
        if len(resolved) > maximum:
            self.interventions.append(f"{path} {len(resolved)} > {maximum}")
            return trim(resolved, maximum)
        return resolved

    def optional_text(self, value: TextLike | None, maximum: int, path: str) -> str | None:
        return None if value is None else self.text(value, maximum, path)

    def identifier(self, value: str, maximum: int, path: str) -> None:
        # Truncating identifiers would break the schema's submission mapping.
        if not 1 <= len(value) <= maximum:
            msg = f"{path} must contain 1-{maximum} characters"
            raise LayoutInvariantError(msg)

    def options(self, options: tuple[OptionPlan, ...], path: str) -> tuple[OptionPlan, ...]:
        labels = fit_labels((item.label for item in options), self.limits.option_label)
        descriptions = fit_labels((item.description or "" for item in options), self.limits.option_description)
        result = []
        for option, label, description in zip(options, labels, descriptions, strict=True):
            if label != option.label or description != (option.description or ""):
                self.interventions.append(f"{path} option {option.key!r} shortened")
            result.append(
                replace(option, label=label, description=description if option.description is not None else None)
            )
        if len({(item.label, item.description or "", item.emoji) for item in result}) < len(result):
            self.warnings.append(f"{path} has identical-looking options")
        return tuple(result)

    def control(self, field: FormField[Any, Any], prefill: object) -> FormControl:
        limits = self.limits
        path = f"form field {field.key!r}"
        if isinstance(
            field,
            TextField
            | IntField
            | FloatField
            | DurationField
            | DateField
            | TimeField
            | DateTimeField
            | ZonedDateTimeField,
        ):
            maximum = field.maximum if isinstance(field, TextField) else None
            minimum = field.minimum if isinstance(field, TextField) else None
            if maximum is not None and maximum > limits.text_input_value:
                self.interventions.append(f"{path} max_length {maximum} > {limits.text_input_value}")
                maximum = limits.text_input_value
            if problem := limits.text_input_problem(minimum, maximum):
                msg = f"{path} has {problem}"
                raise LayoutInvariantError(msg)
            default = None if prefill is None else str(prefill)
            limit = maximum if maximum is not None else limits.text_input_value
            if default is not None and len(default) > limit:
                msg = f"{path} default exceeds {limit} characters. Split the value before editing."
                raise LayoutInvariantError(msg)
            return TextControl(
                paragraph=isinstance(field, TextAreaField),
                default=default,
                placeholder=self.optional_text(field.placeholder, limits.text_input_placeholder, f"{path} placeholder"),
                minimum=minimum,
                maximum=maximum,
            )
        if isinstance(field, ScaleField):
            selected = None if prefill is None else str(prefill)
            count = field.maximum - field.minimum + 1
            radio = field.requires_input and count <= limits.modal_group_options
            if (radio or count <= limits.select_options) and max(
                len(str(field.minimum)), len(str(field.maximum))
            ) <= limits.option_value:
                return ChoiceControl(
                    "radio" if radio else "select",
                    self.options(
                        tuple(
                            OptionPlan(
                                str(point),
                                Text(field.label_for(point)).document(self.localization).plain(),
                                default=str(point) == selected,
                            )
                            for point in field.points
                        ),
                        path,
                    ),
                    minimum=int(field.requires_input),
                )
            return TextControl(
                default=self.optional_text(selected, limits.text_input_value, f"{path} default"),
                placeholder=self.text(
                    f"{field.minimum}\N{EN DASH}{field.maximum}", limits.text_input_placeholder, f"{path} placeholder"
                ),
            )
        if isinstance(field, ChoiceField | MultiChoiceField | CheckboxGroupField):
            multiple = not isinstance(field, ChoiceField)
            if isinstance(field, CheckboxGroupField):
                kind = "checkboxes"
            elif (
                isinstance(field, ChoiceField)
                and field.requires_input
                and 2 <= len(field.options) <= limits.modal_group_options
                and not any(option.emoji is not None for option in field.options)
            ):
                kind = "radio"
            else:
                kind = "select"
            cap = limits.select_options if kind == "select" else limits.modal_group_options
            if not 1 <= len(field.options) <= cap:
                msg = f"Discord choice field {field.key!r} needs 1-{cap} options"
                raise LayoutInvariantError(msg)
            options: list[OptionPlan] = []
            for option in field.options:
                self.identifier(option.key, limits.option_value, f"{path} option key {option.key!r}")
                options.append(
                    OptionPlan(
                        option.key,
                        Text(option.label).document(self.localization).plain(),
                        Text(option.description).document(self.localization).plain()
                        if option.description is not None
                        else None,
                        option.key in prefill if isinstance(prefill, tuple) else option.key == prefill,
                        option.emoji,
                    )
                )
            minimum = int(field.requires_input)
            if isinstance(field, MultiChoiceField | CheckboxGroupField):
                minimum = max(minimum, field.minimum)
            maximum = (
                (len(field.options) if field.maximum is None else field.maximum)
                if isinstance(field, MultiChoiceField | CheckboxGroupField)
                else 1
            )
            if problem := limits.selection_problem(
                minimum, maximum, sum(option.default for option in options), len(options), kind=kind
            ):
                msg = f"{path} has {problem}"
                raise LayoutInvariantError(msg)
            return ChoiceControl(kind, self.options(tuple(options), path), multiple, minimum, maximum)
        if isinstance(field, BoolField):
            return BooleanControl(bool(prefill))
        if isinstance(field, ColorField):
            try:
                return ColorControl(None if prefill is None else field.parse(prefill))
            except FormValueError:
                return ColorControl(None)
        if isinstance(field, EntityField):
            if field.channel_types and field.entity_type is not EntityType.CONVERSATION:
                msg = f"{path} channel_types requires a channel picker"
                raise LayoutInvariantError(msg)
            assert isinstance(prefill, tuple)
            if problem := limits.selection_problem(field.minimum, field.maximum, len(prefill)):
                msg = f"{path} has {problem}"
                raise LayoutInvariantError(msg)
            return EntityControl(
                field.channel_types,
                field.entity_type,
                tuple(EntityRef.decode(key) for key in prefill),
                self.optional_text(field.placeholder, limits.select_placeholder, f"{path} placeholder"),
                max(int(field.requires_input), field.minimum),
                field.maximum,
            )
        if isinstance(field, FileField):
            if problem := limits.file_upload_problem(field.minimum, field.maximum):
                msg = f"{path} has {problem}"
                raise LayoutInvariantError(msg)
            return FileControl(max(int(field.requires_input), field.minimum), field.maximum)
        msg = f"Discord has no adapter for form field {field.key!r} ({type(field).__name__})"
        raise LayoutInvariantError(msg)


def plan_form(
    spec: FormSpec,
    *,
    localization: Localization = NEUTRAL,
    limits: ComponentLimits = COMPONENT_LIMITS,
    strict: bool = False,
) -> DiscordFormPlan:
    """Resolve a schema into controls, rejecting structures Discord cannot represent.

    Display text is trimmed unless strict mode forbids it. Field and option identifiers
    are never repaired, because submissions must still match the original schema.
    """
    adapted = spec.adapt(FORM_CAPABILITIES, maximum_fields=limits.modal_components)
    planner = _Planner(localization, limits)
    title = planner.text(adapted.title, limits.modal_title, "modal title")
    items: list[FieldPlan | StaticTextPlan] = []
    unanswerable = [
        field
        for field in adapted.items
        if isinstance(field, ChoiceField | MultiChoiceField | CheckboxGroupField) and not field.options
    ]
    for field in adapted.items:
        if isinstance(field, FormText):
            items.append(
                StaticTextPlan(planner.text(field.content, limits.modal_text, "modal text display", display=True))
            )
            continue
        if field in unanswerable and len(unanswerable) < len(adapted.field_keys):
            # Discord has no empty menu. Say so instead, unless the form would be left without inputs.
            label = field.label if field.label is not None else field.key
            content = Text(t"{label}: {field.chrome.multi_choice_empty}")
            items.append(StaticTextPlan(planner.text(content, limits.modal_text, f"field {field.key!r}", display=True)))
            continue
        planner.identifier(field.key, limits.custom_id, f"form field {field.key!r} key")
        description = field.description
        if isinstance(field, DateTimeField | ZonedDateTimeField):
            # First, so that trimming a long description keeps it.
            zone = str(field.timezone)
            description = (
                zone if description is None else f"{zone} · {Text(description).document(localization).plain()}"
            )
        items.append(
            FieldPlan(
                field.key,
                planner.text(
                    field.label if field.label is not None else field.key,
                    limits.label_text,
                    f"field {field.key!r} label",
                ),
                planner.optional_text(description, limits.label_description, f"field {field.key!r} description"),
                field.requires_input,
                planner.control(field, adapted.prefill_for(field)),
            )
        )
    if strict and planner.interventions:
        raise LimitViolationError(planner.interventions)
    return DiscordFormPlan(
        spec, localization, limits, strict, title, tuple(items), tuple(planner.interventions), tuple(planner.warnings)
    )
