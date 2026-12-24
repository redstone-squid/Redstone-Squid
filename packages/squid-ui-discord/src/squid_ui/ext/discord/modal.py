"""Build native Discord modals from declarative input specs or portable form schemas.

Builders clamp supported text lengths and check supported structure. They are not a
complete validator for every Discord payload constraint. Submission callbacks receive
raw control values; schema evaluation belongs to the caller.
"""

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, override

import discord
from squid_ui.content.entity import EntityType
from squid_ui.content.text import NEUTRAL, Localization, TextLike, discord_text, resolve_text
from squid_ui.ext.discord.adapter import DISCORD_PY_27_ADAPTER, require_discord_py_capability
from squid_ui.ext.discord.capabilities import DiscordAdapterCapability
from squid_ui.ext.discord.conformance import conform_modal
from squid_ui.ext.discord.emoji import discord_emoji
from squid_ui.ext.discord.entities import default_value
from squid_ui.ext.discord.form_fields import CheckboxGroupField as CheckboxGroupField
from squid_ui.ext.discord.form_fields import EntityField as EntityField
from squid_ui.ext.discord.form_fields import FileField as FileField
from squid_ui.ext.discord.form_planning import (
    BooleanControl,
    ChoiceControl,
    ColorControl,
    DiscordFormPlan,
    EntityControl,
    FieldPlan,
    FileControl,
    StaticTextPlan,
    TextControl,
    plan_form,
)
from squid_ui.ext.discord.limits import COMPONENT_LIMITS, ComponentLimits
from squid_ui.ext.discord.native_items import ColorPicker
from squid_ui.ext.discord.target_types import DiscordPyAdapter
from squid_ui.interactions.forms import FormSpec, FormText, UploadedFile
from squid_ui.planning.target import AdapterProfileView

logger = logging.getLogger(__name__)

type SubmitHandler = Callable[[discord.Interaction, dict[str, str]], Awaitable[None]]
type FormSubmitHandler = Callable[[discord.Interaction, dict[str, object]], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class TextInputSpec:
    label: str
    key: str | None = None
    default: str | None = None
    placeholder: str | None = None
    required: bool = True
    long: bool = False
    min_length: int | None = None
    max_length: int | None = None


@dataclass(frozen=True, slots=True)
class LabelSpec:
    text: TextLike
    input: TextInputSpec
    description: TextLike | None = None


@dataclass(frozen=True, slots=True)
class ModalSpec:
    title: TextLike
    items: tuple[LabelSpec | FormText, ...]


class _SpecModal(discord.ui.Modal):
    def __init__(
        self, spec: ModalSpec, on_submit: SubmitHandler, timeout: float | None, localization: Localization
    ) -> None:
        super().__init__(title=resolve_text(spec.title, localization).plain(), timeout=timeout)
        self._handler = on_submit
        self._inputs: dict[str, discord.ui.TextInput] = {}
        for label in spec.items:
            if isinstance(label, FormText):
                self.add_item(discord.ui.TextDisplay(discord_text(resolve_text(label.content, localization))))
                continue
            field = label.input
            style = discord.TextStyle.paragraph if field.long else discord.TextStyle.short
            text_input: discord.ui.TextInput = discord.ui.TextInput(
                style=style,
                default=field.default,
                placeholder=field.placeholder,
                required=field.required,
                min_length=field.min_length,
                max_length=field.max_length,
            )
            key = field.key or field.label
            if key in self._inputs:
                message = f"duplicate modal input key {key!r}"
                raise ValueError(message)
            self._inputs[key] = text_input
            description = (
                resolve_text(label.description, localization).plain() if label.description is not None else None
            )
            self.add_item(
                discord.ui.Label(
                    text=resolve_text(label.text, localization).plain(), description=description, component=text_input
                )
            )

    @override
    async def on_submit(self, interaction: discord.Interaction) -> None:
        values = {key: text_input.value for key, text_input in self._inputs.items()}
        await self._handler(interaction, values)


class _FormModal(discord.ui.Modal):
    def __init__(self, plan: DiscordFormPlan, on_submit: FormSubmitHandler, timeout: float | None) -> None:
        super().__init__(title=plan.title, timeout=timeout)
        self._handler = on_submit
        self._readers: dict[str, Callable[[], object]] = {}
        for item in plan.items:
            if isinstance(item, StaticTextPlan):
                self.add_item(discord.ui.TextDisplay(item.content))
                continue
            component, reader = _render_control(item)
            self._readers[item.key] = reader
            self.add_item(discord.ui.Label(text=item.label, description=item.description, component=component))

    @override
    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self._handler(interaction, {key: reader() for key, reader in self._readers.items()})


def _render_control(field: FieldPlan) -> tuple[discord.ui.Item[Any], Callable[[], object]]:
    control = field.control
    if isinstance(control, TextControl):
        component = discord.ui.TextInput(
            custom_id=field.key,
            required=field.required,
            style=discord.TextStyle.paragraph if control.paragraph else discord.TextStyle.short,
            default=control.default,
            placeholder=control.placeholder,
            min_length=control.minimum,
            max_length=control.maximum,
        )
        return component, lambda: component.value
    if isinstance(control, ChoiceControl):
        if control.kind == "select":
            component = discord.ui.Select(
                custom_id=field.key,
                required=field.required,
                min_values=control.minimum,
                max_values=control.maximum,
                options=[
                    discord.SelectOption(
                        label=option.label,
                        value=option.key,
                        description=option.description,
                        default=option.default,
                        emoji=discord_emoji(option.emoji),
                    )
                    for option in control.options
                ],
            )
            if control.multiple:
                return component, lambda: component.values
            return component, lambda: component.values[0] if component.values else None
        if control.kind == "radio":
            component = discord.ui.RadioGroup(
                custom_id=field.key,
                required=field.required,
                options=[
                    discord.RadioGroupOption(
                        label=option.label,
                        value=option.key,
                        description=option.description,
                        default=option.default,
                    )
                    for option in control.options
                ],
            )
            return component, lambda: component.value
        component = discord.ui.CheckboxGroup(
            custom_id=field.key,
            required=field.required,
            min_values=control.minimum,
            max_values=control.maximum,
            options=[
                discord.CheckboxGroupOption(
                    label=option.label,
                    value=option.key,
                    description=option.description,
                    default=option.default,
                )
                for option in control.options
            ],
        )
        return component, lambda: component.values
    if isinstance(control, BooleanControl):
        component = discord.ui.Checkbox(custom_id=field.key, default=control.default)
        return component, lambda: component.value
    if isinstance(control, ColorControl):
        component = ColorPicker(custom_id=field.key, required=field.required, default=control.default)
        return component, lambda: component.value
    if isinstance(control, EntityControl):
        select_type = {
            EntityType.USER: discord.ui.UserSelect,
            EntityType.ROLE: discord.ui.RoleSelect,
            EntityType.CONVERSATION: discord.ui.ChannelSelect,
            EntityType.MENTIONABLE: discord.ui.MentionableSelect,
        }[control.entity_type]
        component = select_type(
            custom_id=field.key,
            required=field.required,
            placeholder=control.placeholder,
            min_values=control.minimum,
            max_values=control.maximum,
            default_values=[default_value(value) for value in control.defaults],
        )
        if isinstance(component, discord.ui.ChannelSelect):
            component.channel_types = list(control.channel_types)
        return component, lambda: component.values
    assert isinstance(control, FileControl)
    component = discord.ui.FileUpload(
        custom_id=field.key,
        required=field.required,
        min_values=control.minimum,
        max_values=control.maximum,
    )
    return component, lambda: tuple(_uploaded_file(attachment) for attachment in component.values)


def _uploaded_file(attachment: discord.Attachment) -> UploadedFile:
    return UploadedFile(
        name=attachment.filename,
        media_type=attachment.content_type or "application/octet-stream",
        size=attachment.size,
        url=attachment.url,
        read=attachment.read,
    )


def build_modal(
    spec: ModalSpec,
    *,
    on_submit: SubmitHandler,
    timeout: float | None = None,
    localization: Localization = NEUTRAL,
    limits: ComponentLimits = COMPONENT_LIMITS,
    strict: bool = False,
    adapter: AdapterProfileView[DiscordPyAdapter] = DISCORD_PY_27_ADAPTER,
) -> discord.ui.Modal:
    """Build a modal, truncating supported text fields to their Discord limits.

    Strict mode rejects repairs. Input keys default to their labels and must be unique.
    """
    require_discord_py_capability(adapter, DiscordAdapterCapability.MODAL_FORMS, "build a modal form")
    modal = _SpecModal(spec, on_submit, timeout, localization)
    interventions = conform_modal(modal, strict=strict, limits=limits)
    if interventions:
        logger.warning("modal clamped: %s", "; ".join(interventions))
    return modal


def build_form_modal(
    spec: FormSpec,
    *,
    on_submit: FormSubmitHandler,
    timeout: float | None = None,
    localization: Localization = NEUTRAL,
    limits: ComponentLimits = COMPONENT_LIMITS,
    strict: bool = False,
    adapter: AdapterProfileView[DiscordPyAdapter] = DISCORD_PY_27_ADAPTER,
) -> discord.ui.Modal:
    """Build native controls for a portable form schema and adapter capabilities.

    The callback receives raw values from the field readers. Evaluate the FormSpec before
    using them as validated application values; mounted form dispatch does this for you.
    """
    require_discord_py_capability(adapter, DiscordAdapterCapability.MODAL_FORMS, "build a modal form")
    plan = plan_form(spec, localization=localization, limits=limits, strict=strict)
    return render_form_modal(plan, on_submit=on_submit, timeout=timeout)


def render_form_modal(
    plan: DiscordFormPlan,
    *,
    on_submit: FormSubmitHandler,
    timeout: float | None = None,
) -> discord.ui.Modal:
    """Instantiate a validated plan with fresh controls and submission readers."""
    if plan.interventions:
        logger.warning("form modal clamped: %s", "; ".join(plan.interventions))
    return _FormModal(plan, on_submit, timeout)
