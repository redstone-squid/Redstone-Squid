"""Render adapted portable form fields as native HTML controls."""

import math
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, tzinfo
from typing import Any, cast
from urllib.parse import quote

from squid_ui.chrome import Chrome
from squid_ui.chrome import default as default_chrome
from squid_ui.content.emoji import emoji_label
from squid_ui.content.temporal import NonexistentTimeMode, resolve_local_datetime, timezone_from_name
from squid_ui.content.text import Localization, Text, TextLike
from squid_ui.ext.html import scene
from squid_ui.ext.html._text import has_blocks, html_text
from squid_ui.interactions import forms as form_types
from squid_ui.planning.realizations import ControlRealization

# Keep percentage scales selectable. Larger ranges use a bounded number input.
_MAX_SCALE_OPTIONS = 101
_NATIVE_INTEGER = re.compile(r"-?[0-9]+")
_NATIVE_FLOAT = re.compile(r"-?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")


def _attributes(
    *values: tuple[scene.HtmlAttributeName, scene.HtmlAttributeValue | None],
) -> tuple[scene.HtmlAttribute, ...]:
    return tuple(scene.HtmlAttribute(name, value) for name, value in values if value is not None)


def _option(
    value: str, label: str, *, selected: bool, description: str | None = None, disabled: bool = False
) -> scene.HtmlElement:
    """Native options use plain text, with any additional description in the title."""
    attr = scene.HtmlAttributeName
    return scene.HtmlElement(
        scene.HtmlTag.OPTION,
        (scene.HtmlText(label),),
        attributes=_attributes(
            (attr.VALUE, value),
            (attr.TITLE, description),
            (attr.DISABLED, disabled or None),
            (attr.SELECTED, selected or None),
        ),
    )


def _scalar(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, date | datetime | time):
        return value.isoformat()
    return "" if value is None else str(value)


def _wall_bound(bound: datetime | None, zone: tzinfo) -> datetime | None:
    if bound is None:
        return None
    local = bound.astimezone(UTC).astimezone(zone)
    # A single wall-time constraint cannot express a cut through a repeated hour.
    if local.replace(fold=1 - local.fold).utcoffset() != local.utcoffset():
        return None
    return local.replace(tzinfo=None)


def _temporal_input(
    field: form_types.DateField[Any]
    | form_types.TimeField[Any]
    | form_types.DateTimeField[Any]
    | form_types.ZonedDateTimeField[Any],
    value: str,
) -> tuple[str, str, tuple[scene.HtmlAttribute, ...]]:
    """Use native controls only when they preserve the prefill and its precision."""
    attr = scene.HtmlAttributeName
    extra: tuple[scene.HtmlAttribute, ...] = ()
    try:
        if isinstance(field, form_types.DateField):
            return (
                "date",
                date.fromisoformat(value).isoformat() if value else "",
                _attributes(
                    (attr.MIN, field.minimum.isoformat() if field.minimum else None),
                    (attr.MAX, field.maximum.isoformat() if field.maximum else None),
                ),
            )
        if isinstance(field, form_types.TimeField):
            kind = "time"
            local = time.fromisoformat(value) if value else None
            minimum, maximum = field.minimum, field.maximum
        else:
            kind = "datetime-local"
            extra = _attributes((attr.TIMEZONE, str(field.timezone)))
            zone = timezone_from_name(field.timezone) if isinstance(field.timezone, str) else field.timezone
            local = datetime.fromisoformat(value) if value else None
            if local is not None and local.tzinfo is None:
                # A rejected fold needs a text field for the explicit offset. Out-of-range
                # wall times can still be corrected with the native picker.
                resolve_local_datetime(local, zone, field.ambiguous, field.nonexistent)
            minimum = _wall_bound(field.minimum, zone)
            maximum = _wall_bound(field.maximum, zone)
            if field.nonexistent is NonexistentTimeMode.SHIFT_FORWARD and zone.utcoffset(None) is None:
                # A skipped wall time below this minimum can shift into the valid range.
                minimum = None
    except ValueError, OverflowError:
        return "text", value, extra
    if local is not None and local.tzinfo is not None:
        return "text", value, extra
    if any(item is not None and item.microsecond % 1000 for item in (local, minimum, maximum)):
        return "text", value, extra
    return (
        kind,
        local.isoformat(timespec="milliseconds" if local.microsecond else "seconds") if local else "",
        extra
        + _attributes(
            (attr.MIN, minimum.isoformat(timespec="milliseconds") if minimum else None),
            (attr.MAX, maximum.isoformat(timespec="milliseconds") if maximum else None),
            (attr.STEP, "any"),
        ),
    )


@dataclass(frozen=True, slots=True)
class HtmlFormRenderer:
    localization: Localization
    chrome: Chrome

    def render[ContextT](
        self, binding: form_types.FormBinding[ContextT], control: ControlRealization
    ) -> scene.HtmlElement:
        spec = binding.spec
        children: list[scene.HtmlNode] = [self.element(scene.HtmlTag.LEGEND, self.text(spec.title))]
        for item in spec.items:
            if isinstance(item, form_types.FormText):
                nodes = Text(item.content).document(self.localization).nodes
                body = html_text(nodes)
                children.append(body if has_blocks(nodes) else self.element(scene.HtmlTag.P, body))
            else:
                children.append(self._form_field(binding.key, spec, item))
        action = scene.HtmlActionRef(binding.key, binding.mode)
        label = binding.label if control.emoji is None else Text(control.emoji.plain + " ") + binding.label
        children.append(
            self.element(
                scene.HtmlTag.BUTTON,
                self.text(label),
                attributes=_attributes(
                    (scene.HtmlAttributeName.TYPE, "submit"), (scene.HtmlAttributeName.TONE, control.style.value)
                ),
                action=action,
                form=scene.HtmlFormRef(binding.key),
            )
        )
        return self.element(
            scene.HtmlTag.FORM,
            self.element(
                scene.HtmlTag.FIELDSET,
                *children,
                attributes=_attributes((scene.HtmlAttributeName.DISABLED, control.disabled or None)),
            ),
            attributes=_attributes((scene.HtmlAttributeName.CLASS, "squid-form")),
            action=action,
            form=scene.HtmlFormRef(binding.key),
        )

    def text(self, value: TextLike) -> scene.HtmlNode:
        return html_text(Text(value).document(self.localization).nodes)

    def _resolved(self, value: TextLike) -> str:
        return Text(value).document(self.localization).plain()

    def element(
        self,
        tag: scene.HtmlTag,
        *children: scene.HtmlNode,
        attributes: tuple[scene.HtmlAttribute, ...] = (),
        action: scene.HtmlActionRef | None = None,
        form: scene.HtmlFormRef | None = None,
    ) -> scene.HtmlElement:
        return scene.HtmlElement(tag, tuple(children), attributes, action=action, form=form)

    def _form_field[ContextT](
        self, form_key: str, spec: form_types.FormSpec[ContextT], field: form_types.FormField[Any, Any]
    ) -> scene.HtmlElement:
        # Escape each segment separately so user keys cannot collide with separators or suffixes.
        control_id = f"squid:{quote(form_key, safe='')}:{quote(field.key, safe='')}"
        description_id = f"{control_id}:description"
        common = _attributes(
            (scene.HtmlAttributeName.ID, control_id),
            (scene.HtmlAttributeName.NAME, field.key),
            (scene.HtmlAttributeName.REQUIRED, True if field.requires_input else None),
            (scene.HtmlAttributeName.ARIA_DESCRIBEDBY, description_id if field.description is not None else None),
        )
        if isinstance(field, form_types.TextField):
            common += _attributes(
                (scene.HtmlAttributeName.MINLENGTH, field.minimum),
                # HTML counts UTF-16 units before trimming. Let TextField enforce positive limits.
                (scene.HtmlAttributeName.MAXLENGTH, 0 if field.maximum == 0 else None),
            )
        prefill = spec.prefill_for(field)
        label_text = (self.text(cast(TextLike, field.label)),)
        if isinstance(field, form_types.TextAreaField):
            control = self.element(
                scene.HtmlTag.TEXTAREA,
                scene.HtmlText(_scalar(prefill)),
                attributes=common
                + _attributes((scene.HtmlAttributeName.PLACEHOLDER, self._optional_text(field.placeholder))),
                form=scene.HtmlFormRef(form_key, field.key),
            )
        elif isinstance(field, form_types.ChoiceField | form_types.MultiChoiceField) or (
            isinstance(field, form_types.ScaleField)
            and field.maximum - field.minimum < _MAX_SCALE_OPTIONS
            and (prefill in (None, "") or any(str(point) == prefill for point in field.points))
        ):
            control = self._select(field, prefill, form_key, common)
        else:
            input_type = "text"
            extra: tuple[scene.HtmlAttribute, ...] = ()
            if isinstance(field, form_types.IntField | form_types.ScaleField | form_types.FloatField):
                # Browsers clear malformed numbers and can normalize exponent or decimal
                # spellings that the integer parser rejects. Keep those retries as text.
                floating = isinstance(field, form_types.FloatField)
                pattern = _NATIVE_FLOAT if floating else _NATIVE_INTEGER
                number = _scalar(prefill)
                if not number or (pattern.fullmatch(number) and math.isfinite(float(number))):
                    input_type = "number"
                    extra = _attributes(
                        (scene.HtmlAttributeName.MIN, field.minimum),
                        (scene.HtmlAttributeName.MAX, field.maximum),
                        (scene.HtmlAttributeName.STEP, "any" if floating else 1),
                    )
            elif isinstance(
                field,
                form_types.DateField | form_types.TimeField | form_types.DateTimeField | form_types.ZonedDateTimeField,
            ):
                input_type, prefill, extra = _temporal_input(field, _scalar(prefill))
                if isinstance(field, form_types.DateTimeField | form_types.ZonedDateTimeField):
                    label_text += (scene.HtmlText(f" ({field.timezone})"),)
            elif isinstance(field, form_types.ColorField):
                # A color input always submits a color, so use one only when it cannot invent an answer.
                if field.requires_input and re.fullmatch("#[0-9A-Fa-f]{6}", _scalar(prefill) or ""):
                    input_type = "color"
            elif isinstance(field, form_types.BoolField):
                input_type = "checkbox"
                extra = _attributes((scene.HtmlAttributeName.CHECKED, True if prefill else None))
            placeholder = getattr(field, "placeholder", None)
            control = self.element(
                scene.HtmlTag.INPUT,
                attributes=common
                + _attributes(
                    (scene.HtmlAttributeName.TYPE, input_type),
                    (
                        scene.HtmlAttributeName.VALUE,
                        None if isinstance(field, form_types.BoolField) else _scalar(prefill),
                    ),
                    (scene.HtmlAttributeName.PLACEHOLDER, self._optional_text(placeholder)),
                )
                + extra,
                form=scene.HtmlFormRef(form_key, field.key),
            )
        label = self.element(
            scene.HtmlTag.LABEL,
            *label_text,
            attributes=_attributes((scene.HtmlAttributeName.FOR, control_id)),
        )
        children: list[scene.HtmlNode] = (
            [control, label] if isinstance(field, form_types.BoolField) else [label, control]
        )
        if field.description is not None:
            children.append(
                self.element(
                    scene.HtmlTag.SMALL,
                    self.text(field.description),
                    attributes=_attributes((scene.HtmlAttributeName.ID, description_id)),
                )
            )
        return self.element(
            scene.HtmlTag.DIV, *children, attributes=_attributes((scene.HtmlAttributeName.CLASS, "squid-field"))
        )

    def _select(
        self,
        field: form_types.ChoiceField[Any, Any] | form_types.MultiChoiceField[Any, Any] | form_types.ScaleField[Any],
        prefill: object,
        form_key: str,
        attributes: tuple[scene.HtmlAttribute, ...],
    ) -> scene.HtmlElement:
        attr = scene.HtmlAttributeName
        selected = set(prefill) if isinstance(prefill, tuple) else {_scalar(prefill)}
        options: list[scene.HtmlElement] = []
        multiple = False
        if isinstance(field, form_types.MultiChoiceField):
            maximum = len(field.options) if field.maximum is None else field.maximum
            if maximum == 0:
                selected.clear()
            # Preserve every submitted key when retrying an overfull selection.
            multiple = maximum > 1 or len(selected) > 1
            attributes += _attributes(
                (attr.MULTIPLE, multiple or None),
                (attr.DISABLED, True if maximum == 0 else None),
                (attr.SELECTION_MIN, max(int(field.requires_input), field.minimum)),
                (attr.SELECTION_MAX, maximum),
            )
        if not multiple:
            # A native single select otherwise picks its first real answer on its own.
            chrome = self.chrome if field.chrome is default_chrome else field.chrome
            options.append(_option("", self._resolved(chrome.unanswered), selected=not selected or "" in selected))
        if isinstance(field, form_types.ScaleField):
            options.extend(
                _option(str(point), self._resolved(field.label_for(point)), selected=str(point) in selected)
                for point in field.points
            )
        else:
            options.extend(
                _option(
                    option.key,
                    emoji_label(self._resolved(option.label), option.emoji),
                    description=self._optional_text(option.description),
                    selected=option.key in selected,
                )
                for option in field.options
            )
        return self.element(
            scene.HtmlTag.SELECT, *options, attributes=attributes, form=scene.HtmlFormRef(form_key, field.key)
        )

    def _optional_text(self, value: TextLike | None) -> str | None:
        return None if value is None else self._resolved(value)
