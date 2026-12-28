"""Build and validate a Slack modal's portable form fields without another planner."""

import hashlib
from dataclasses import dataclass, replace
from datetime import date, time
from string.templatelib import Template
from typing import Any

from squid_i18n import Text as TextExpression
from squid_ui.authoring.semantic import Document, DocumentLike, FormTrigger
from squid_ui.chrome import Chrome
from squid_ui.chrome import default as default_chrome
from squid_ui.content.emoji import EmojiLike, emoji_label, normalize_emoji
from squid_ui.content.text import Localization, Text, TextLike, trim
from squid_ui.errors import LayoutInvariantError
from squid_ui.ext.slack import scene
from squid_ui.ext.slack._text import menu_options
from squid_ui.ext.slack.limits import SlackModalLimits
from squid_ui.interactions import forms
from squid_ui.planning.controls import Option
from squid_ui.target_types import Structure


def _nested_form(node: object) -> bool:
    return isinstance(node, FormTrigger) or any(_nested_form(child) for _, child in Structure.children(node))


def validate_modal_form(rendered: DocumentLike[Any]) -> None:
    document = Document.of(rendered)
    roots = tuple(child for child in document.children if isinstance(child, FormTrigger))
    if len(roots) != 1:
        message = "Slack modal planning requires exactly one top-level ui.form_trigger()"
        raise LayoutInvariantError(message)
    if not roots[0].available:
        message = "Slack modal planning requires an available form trigger"
        raise LayoutInvariantError(message)
    if any(_nested_form(child) for child in document.children if child is not roots[0]):
        message = "Slack modal forms must be top-level, not nested in surrounding content"
        raise LayoutInvariantError(message)


@dataclass(frozen=True, slots=True)
class SlackFormRenderer:
    """Build a form's input blocks, trimming short text Slack limits. The block audit checks the rest."""

    limits: SlackModalLimits
    localization: Localization
    chrome: Chrome

    def plain(self, value: TextLike, *, emoji: EmojiLike | None = None, limit: int | None = None) -> scene.SlackText:
        content = Text(value).document(self.localization).plain()
        if limit is not None:
            content = trim(content, limit)
        return scene.SlackText(
            emoji_label(content, emoji, limit=limit), scene.SlackTextKind.PLAIN, emoji=False, verbatim=None
        )

    def _chrome(self, field: forms.FormField[Any, Any]) -> Chrome:
        return self.chrome if field.chrome is default_chrome else field.chrome

    def _stable_id(self, value: str, path: str) -> None:
        if not value or len(value) > self.limits.components.action_id:
            message = f"{path}: Slack action ids must contain 1-{self.limits.components.action_id} characters"
            raise LayoutInvariantError(message)

    def blocks[ContextT](self, trigger: forms.FormBinding[ContextT], path: str) -> tuple[scene.SlackBlock, ...]:
        spec = trigger.spec
        blocks: list[scene.SlackBlock] = []
        for index, item in enumerate(spec.items):
            item_path = f"{path}.{index}"
            if isinstance(item, forms.FormText):
                blocks.append(scene.SlackSection(self.plain(item.content)))
                continue
            if isinstance(item, forms.ChoiceField | forms.MultiChoiceField) and not item.options:
                # Only an optional field can have no options. Slack has no empty menu.
                label = "" if item.label is None else item.label
                blocks.append(scene.SlackSection(self.plain(Text(t"{label}: {self._chrome(item).multi_choice_empty}"))))
                continue
            blocks.append(self._form_field(trigger.key, spec, item, item_path))
        return tuple(blocks)

    def _form_field[ContextT](
        self,
        form_key: str,
        spec: forms.FormSpec[ContextT],
        field: forms.FormField[Any, Any],
        path: str,
    ) -> scene.SlackInput:
        self._stable_id(field.key, path)
        if field.label is None:
            message = f"{path}: adapted form field has no label"
            raise LayoutInvariantError(message)
        label = self.plain(field.label)
        if isinstance(field, forms.DateTimeField | forms.ZonedDateTimeField):
            label = replace(label, content=f"{label.content} ({field.timezone})")
        hint = None if field.description is None else self.plain(field.description)
        prefill = spec.prefill_for(field)
        element = self._form_element(field, prefill, path)
        block_id = f"{form_key}:{field.key}"
        if len(block_id) > self.limits.components.block_id:
            digest = hashlib.blake2s(block_id.encode(), digest_size=8).hexdigest()
            # Unhashed IDs always contain a colon between the form and field keys.
            block_id = f"form-{digest}"
        return scene.SlackInput(block_id, label, element, optional=not field.requires_input, hint=hint)

    def _form_element(self, field: forms.FormField[Any, Any], prefill: object, path: str) -> scene.SlackInputElement:
        components = self.limits.components
        placeholder_value: object = getattr(field, "placeholder", None)
        if placeholder_value is not None and not isinstance(placeholder_value, str | TextExpression | Template):
            message = f"{path}: form field placeholder is not text"
            raise LayoutInvariantError(message)
        placeholder = None if placeholder_value is None else self.plain(placeholder_value, limit=components.placeholder)
        initial = None if prefill is None else str(prefill)
        if isinstance(
            field,
            forms.TextField | forms.ColorField | forms.DurationField | forms.DateTimeField | forms.ZonedDateTimeField,
        ):
            minimum, maximum = (field.minimum, field.maximum) if isinstance(field, forms.TextField) else (None, None)
            if maximum is not None:
                # Slack accepts a maximum in this range, whatever the field allows.
                maximum = min(max(maximum, 1), components.text_input_length)
            return scene.SlackTextInput(
                field.key,
                initial,
                placeholder,
                multiline=isinstance(field, forms.TextAreaField),
                minimum_length=minimum,
                maximum_length=maximum,
            )
        if isinstance(field, forms.IntField | forms.FloatField) or (
            isinstance(field, forms.ScaleField)
            and field.maximum - field.minimum + 1 > self.limits.components.select_options
        ):
            number = scene.SlackNumberInput(
                field.key,
                initial or None,
                decimal_allowed=isinstance(field, forms.FloatField),
                minimum=None if field.minimum is None else str(field.minimum),
                maximum=None if field.maximum is None else str(field.maximum),
                placeholder=placeholder,
            )
            if not number.valid_initial_value:
                return scene.SlackTextInput(field.key, initial, placeholder)
            return number
        if isinstance(field, forms.DateField | forms.TimeField):
            # Keep attempted answers editable when a native picker cannot represent them.
            try:
                if isinstance(field, forms.DateField):
                    day = date.fromisoformat(initial).isoformat() if initial else None
                    return scene.SlackDatePicker(field.key, day, placeholder)
                if any(bound and (bound.second or bound.microsecond) for bound in (field.minimum, field.maximum)):
                    return scene.SlackTextInput(field.key, initial, placeholder)
                if not initial:
                    return scene.SlackTimePicker(field.key, None, placeholder)
                clock = time.fromisoformat(initial)
            except ValueError:
                return scene.SlackTextInput(field.key, initial, placeholder)
            if clock.second or clock.microsecond or clock.tzinfo is not None:
                return scene.SlackTextInput(field.key, initial, placeholder)
            return scene.SlackTimePicker(field.key, clock.isoformat(timespec="minutes"), placeholder)
        if isinstance(field, forms.BoolField):
            option = scene.SlackOption(self.plain(self._chrome(field).on), "true")
            selected = ("true",) if bool(prefill) else ()
            return scene.SlackCheckboxes(field.key, (option,), selected)
        if isinstance(field, forms.ScaleField):
            options = menu_options(
                tuple(
                    Option(Text(field.label_for(value)).document(self.localization).plain(), str(value))
                    for value in field.points
                ),
                components,
            )
            selected = tuple(option.value for option in options if option.value == initial)
            if initial and not selected:
                return scene.SlackTextInput(field.key, initial, placeholder)
            return self._choice_element(field, options, selected)
        if isinstance(field, forms.ChoiceField | forms.MultiChoiceField):
            options = menu_options(
                tuple(
                    Option(
                        Text(option.label).document(self.localization).plain(),
                        option.key,
                        None
                        if option.description is None
                        else Text(option.description).document(self.localization).plain(),
                        emoji=normalize_emoji(option.emoji),
                    )
                    for option in field.options
                ),
                components,
            )
            selected = prefill if isinstance(prefill, tuple) else (() if initial is None else (initial,))
            return self._choice_element(field, options, selected)
        message = f"{path}: Slack cannot represent form field {type(field).__name__}"
        raise LayoutInvariantError(message)

    def _choice_element(
        self,
        field: forms.ChoiceField[Any, Any] | forms.MultiChoiceField[Any, Any] | forms.ScaleField[Any],
        options: tuple[scene.SlackOption, ...],
        selected: tuple[str, ...],
    ) -> scene.SlackInputElement:
        minimum = int(field.requires_input)
        maximum = 1
        if isinstance(field, forms.MultiChoiceField):
            minimum = max(minimum, field.minimum)
            maximum = len(options) if field.maximum is None else field.maximum
            # Slack rejects a cap of zero or below the initial selections. Keep an overfull
            # retry editable and let the field parser enforce the original maximum.
            maximum = min(max(maximum, len(selected), 1), len(options))
            # Checkboxes cannot enforce a cap below the number of options.
            if maximum == len(options) <= self.limits.components.choice_options:
                return scene.SlackCheckboxes(field.key, options, selected)
        elif field.requires_input and len(options) <= self.limits.components.choice_options:
            return scene.SlackRadioButtons(field.key, options, selected[0] if selected else None)
        # A select also lets readers clear an optional single choice.
        return scene.SlackSelect(
            action_id=field.key,
            options=options,
            initial_values=selected,
            minimum=minimum,
            maximum=maximum,
        )
