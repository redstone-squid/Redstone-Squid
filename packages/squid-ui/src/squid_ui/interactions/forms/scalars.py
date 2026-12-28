"""Text, numeric, boolean, color and scale fields."""

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from sys import float_info
from typing import Any, ClassVar, Literal, Self, override

from squid_ui.content.text import Text, TextLike
from squid_ui.interactions.forms.fields import FormField, FormValueError, _check_bounds, _check_integer_bounds, _invalid
from squid_ui.palette import Color

_HEX_COLOR = re.compile(r"#?([0-9a-fA-F]{6})")


@dataclass(frozen=True, slots=True)
class TextField[RequiredT: (Literal[True], Literal[False]) = Literal[True]](FormField[str, RequiredT]):
    """A single-line text value."""

    placeholder: TextLike | None = None
    minimum: int | None = None
    maximum: int | None = None
    strip: bool = True

    def __post_init__(self) -> None:
        minimum = self.minimum if self.minimum is not None else 0
        _check_integer_bounds(minimum, self.maximum)
        if minimum < 0:
            message = "Minimum text length cannot be negative"
            raise ValueError(message)
        if self.requires_input and self.maximum == 0:
            message = "A required text field must allow at least one character"
            raise ValueError(message)

    @override
    def parse(self, raw: object) -> str | None:
        value = "" if self._missing(raw) else str(raw)
        if self.strip:
            value = value.strip()
        if self._optional(value):
            return None
        if self.minimum is not None and len(value) < self.minimum:
            minimum = self.minimum
            _invalid(self.chrome.form_text_minimum(minimum))
        if self.maximum is not None and len(value) > self.maximum:
            maximum = self.maximum
            _invalid(self.chrome.form_text_maximum(maximum))
        return value


@dataclass(frozen=True, slots=True)
class TextAreaField[RequiredT: (Literal[True], Literal[False]) = Literal[True]](TextField[RequiredT]):
    """A multi-line text value."""


@dataclass(frozen=True, slots=True)
class TextParts:
    """Edit a long answer in smaller inputs, even across several forms."""

    fields: tuple[TextAreaField[Any], ...]
    separator: str

    @classmethod
    def from_field(cls, field: TextField[Any], *, limit: int, lines: bool = False) -> Self:
        """Leave room to type and prefer breaks between words.

        With lines=True, keep each line whole and restore the newline between
        inputs. If one line cannot fit, use continuous text instead.
        """
        text = field.default or ""
        if limit < 1:
            message = "Each part must fit at least one character"
            raise ValueError(message)
        separate = lines and all(len(line) <= limit for line in text.split("\n"))
        parts: list[str] = []
        start = 0
        while len(text) - start > limit:
            # Balance the remaining parts rather than filling the first input
            # to capacity and forcing the reader to move text before inserting.
            remaining = len(text) - start
            count = -(-remaining // limit)
            preferred = start + remaining // count
            end = text.rfind("\n", start, preferred + 1)
            if separate:
                if end < start:
                    end = text.index("\n", start, start + limit + 1)
            else:
                earliest = max(start + (preferred - start) // 2, len(text) - (count - 1) * limit - 1)
                if end < earliest:
                    end = text.rfind(" ", earliest, preferred)
                end = end + 1 if earliest <= end < start + limit else preferred
            parts.append(text[start:end])
            start = end + int(separate)
        parts.append(text[start:])
        label = field.label or field.key
        total = len(parts)
        return cls(
            tuple(
                TextAreaField[Any](
                    key=f"{field.key}.{i}",
                    label=Text(t"{i!s}/{total!s} · {label}"),
                    default=part,
                    strip=False,
                    required=False,
                    maximum=limit,
                    placeholder=field.placeholder,
                    description=field.description,
                )
                for i, part in enumerate(parts, 1)
            ),
            "\n" if separate else "",
        )

    def apply(self, changes: Mapping[str, object]) -> str:
        """Join changed inputs with the original text of every other part."""
        return self.separator.join(str(changes.get(field.key, field.default) or "") for field in self.fields)


@dataclass(frozen=True, slots=True)
class IntField[RequiredT: (Literal[True], Literal[False]) = Literal[True]](FormField[int, RequiredT]):
    """An integer constrained by optional inclusive bounds."""

    minimum: int | None = None
    maximum: int | None = None
    placeholder: TextLike | None = None

    def __post_init__(self) -> None:
        _check_integer_bounds(self.minimum, self.maximum)

    @override
    def parse(self, raw: object) -> int | None:
        if self._optional(raw):
            return None
        try:
            value = int(str(raw).strip())
        except ValueError:
            _invalid(self.chrome.form_integer_format)
        if self.minimum is not None and value < self.minimum:
            minimum = self.minimum
            _invalid(self.chrome.form_number_minimum(minimum))
        if self.maximum is not None and value > self.maximum:
            maximum = self.maximum
            _invalid(self.chrome.form_number_maximum(maximum))
        return value


@dataclass(frozen=True, slots=True)
class FloatField[RequiredT: (Literal[True], Literal[False]) = Literal[True]](FormField[float, RequiredT]):
    """A finite floating-point number constrained by optional inclusive bounds."""

    minimum: float | None = None
    maximum: float | None = None
    placeholder: TextLike | None = None

    def __post_init__(self) -> None:
        for bound in (self.minimum, self.maximum):
            if bound is not None and (isinstance(bound, bool) or not -float_info.max <= bound <= float_info.max):
                message = "FloatField bounds must be finite numbers in range"
                raise ValueError(message)
        _check_bounds(self.minimum, self.maximum)

    @override
    def parse(self, raw: object) -> float | None:
        if self._optional(raw):
            return None
        try:
            value = float(str(raw).strip())
        except ValueError:
            _invalid(self.chrome.form_number_format)
        if not math.isfinite(value):
            _invalid(self.chrome.form_number_finite)
        if self.minimum is not None and value < self.minimum:
            minimum = self.minimum
            _invalid(self.chrome.form_number_minimum(minimum))
        if self.maximum is not None and value > self.maximum:
            maximum = self.maximum
            _invalid(self.chrome.form_number_maximum(maximum))
        return value


@dataclass(frozen=True, slots=True)
class ScaleField[RequiredT: (Literal[True], Literal[False]) = Literal[True]](FormField[int, RequiredT]):
    """One point on an inclusive ordinal scale, such as a 1-5 rating.

    Portable by construction: a target with a radio-group shape draws the whole span, and one
    without draws a number the reader types. `labels` names individual points — the endpoints
    are the usual case — and unnamed points show their number.
    """

    minimum: int = 1
    maximum: int = 5
    labels: Mapping[int, TextLike] | None = None

    def __post_init__(self) -> None:
        _check_integer_bounds(self.minimum, self.maximum, allow_none=False)
        if self.maximum == self.minimum:
            message = f"ScaleField {self.key!r} needs maximum greater than minimum"
            raise ValueError(message)

    @property
    def points(self) -> range:
        """Every value on the scale, low to high."""
        return range(self.minimum, self.maximum + 1)

    def label_for(self, value: int) -> TextLike:
        """The reader-facing text for one point."""
        named = None if self.labels is None else self.labels.get(value)
        return str(value) if named is None else named

    @override
    def parse(self, raw: object) -> int | None:
        if self._optional(raw):
            return None
        try:
            value = int(str(raw).strip())
        except ValueError:
            minimum = self.minimum
            maximum = self.maximum
            _invalid(self.chrome.form_scale_integer(minimum, maximum))
        if not self.minimum <= value <= self.maximum:
            minimum = self.minimum
            maximum = self.maximum
            _invalid(self.chrome.form_scale_range(minimum, maximum))
        return value

    @override
    def format(self, value: object) -> str | None:
        if self._missing(value):
            return None
        # The same prefill is a radio option key or an editable text default.
        try:
            return str(int(str(value).strip()))
        except ValueError:
            return str(value)


@dataclass(frozen=True, slots=True)
class ColorField[RequiredT: (Literal[True], Literal[False]) = Literal[True]](FormField[Color, RequiredT]):
    """An RGB color such as ``0x3498DB``, entered as ``#3498DB`` where there is no native picker."""

    placeholder: ClassVar[str] = "#RRGGBB"

    @override
    def parse(self, raw: object) -> Color | None:
        if self._optional(raw):
            return None
        if isinstance(raw, int) and not isinstance(raw, bool) and 0 <= raw <= 0xFFFFFF:
            return raw
        match = _HEX_COLOR.fullmatch(str(raw).strip())
        if match is None:
            _invalid(self.chrome.form_color_format)
        return int(match[1], 16)

    @override
    def format(self, value: object) -> str | None:
        """Write a color as ``#RRGGBB``, keeping other attempted text for a retry."""
        if self._missing(value):
            return None
        return f"#{value:06X}" if isinstance(value, int) and not isinstance(value, bool) else str(value)


@dataclass(frozen=True, slots=True)
class BoolField[RequiredT: (Literal[True], Literal[False]) = Literal[True]](FormField[bool, RequiredT]):
    """Parse a checkbox value; missing input means False even when required is True."""

    @property
    @override
    def requires_input(self) -> bool:
        return False

    @override
    def parse(self, raw: object) -> bool:
        if self._optional(raw):
            return False
        # A checkbox group with a single option submits its selected keys.
        if isinstance(raw, list | tuple) and len(raw) == 1:
            raw = raw[0]
        if isinstance(raw, bool):
            return raw
        normalized = str(raw).strip().casefold()
        if normalized in {"1", "true", "yes", "on"}:
            return True
        if normalized in {"0", "false", "no", "off"}:
            return False
        return _invalid(self.chrome.form_invalid_boolean)

    @override
    def changed(self, raw: object, original: object) -> bool:
        return bool(self.format(raw)) != bool(self.format(original))

    @override
    def format(self, value: object) -> bool | None:
        if not isinstance(value, str | int | list | tuple):
            return None
        try:
            return self.parse(value)
        except FormValueError:
            return None
