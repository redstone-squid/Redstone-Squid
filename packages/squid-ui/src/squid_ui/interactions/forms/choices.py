"""Typed values selected by one or more option keys."""

from dataclasses import dataclass
from typing import Literal, override

from squid_ui.content.emoji import EmojiLike, normalize_emoji
from squid_ui.content.text import TextLike
from squid_ui.interactions.forms.fields import FormField, _invalid


@dataclass(frozen=True, slots=True)
class ChoiceOption[ValueT]:
    """One submitted key, reader-facing label, and typed value."""

    key: str
    label: TextLike
    value: ValueT
    description: TextLike | None = None
    emoji: EmojiLike | None = None

    def __post_init__(self) -> None:
        if not self.key:
            message = "ChoiceOption needs a nonempty key. An empty string means no answer."
            raise ValueError(message)
        object.__setattr__(self, "emoji", normalize_emoji(self.emoji))


@dataclass(frozen=True, slots=True)
class ChoiceField[ValueT, RequiredT: (Literal[True], Literal[False]) = Literal[True]](FormField[ValueT, RequiredT]):
    """A single choice mapped from a stable submitted key to a typed value."""

    options: tuple[ChoiceOption[ValueT], ...] = ()

    def __post_init__(self) -> None:
        if self.requires_input and not self.options:
            message = "A required ChoiceField needs at least one option"
            raise ValueError(message)
        keys = [option.key for option in self.options]
        if len(set(keys)) != len(keys):
            message = f"ChoiceField option keys must be unique: {keys!r}"
            raise ValueError(message)

    @override
    def parse(self, raw: object) -> ValueT | None:
        if self._optional(raw):
            return None
        key = str(raw)
        option = next((option for option in self.options if option.key == key), None)
        if option is None:
            _invalid(self.chrome.form_invalid_choice)
        return option.value

    @override
    def format(self, value: object) -> str | None:
        if value is None:
            return None
        return next((option.key for option in self.options if option.value == value), self.format_attempted(value))

    @override
    def format_attempted(self, raw: object) -> str | None:
        return next((option.key for option in self.options if option.key == raw), None)


@dataclass(frozen=True, slots=True)
class MultiChoiceField[ValueT, RequiredT: (Literal[True], Literal[False]) = Literal[True]](
    FormField[tuple[ValueT, ...], RequiredT]
):
    """Return distinct selected values in declaration order.

    Repeated keys count once. Missing optional input returns an empty tuple; required
    input must select at least one option even when minimum is zero.
    """

    options: tuple[ChoiceOption[ValueT], ...] = ()
    minimum: int = 0
    maximum: int | None = None

    def __post_init__(self) -> None:
        keys = [option.key for option in self.options]
        if len(set(keys)) != len(keys):
            message = f"MultiChoiceField option keys must be unique: {keys!r}"
            raise ValueError(message)
        maximum = len(self.options) if self.maximum is None else self.maximum
        if self.requires_input and maximum < 1:
            message = "A required MultiChoiceField must allow at least one selection"
            raise ValueError(message)
        if self.minimum < 0 or maximum < self.minimum or maximum > len(self.options):
            message = "MultiChoiceField bounds must satisfy 0 <= minimum <= maximum <= len(options)"
            raise ValueError(message)

    @override
    def parse(self, raw: object) -> tuple[ValueT, ...]:
        if self._optional(raw):
            return ()
        submitted = tuple(str(value) for value in raw) if isinstance(raw, list | tuple) else (str(raw),)
        by_key = {option.key: option for option in self.options}
        if any(key not in by_key for key in submitted):
            _invalid(self.chrome.form_invalid_choices)
        selected = set(submitted)
        values = tuple(option.value for option in self.options if option.key in selected)
        if len(values) < self.minimum:
            minimum = self.minimum
            _invalid(self.chrome.form_selection_minimum(minimum))
        maximum = len(self.options) if self.maximum is None else self.maximum
        if len(values) > maximum:
            _invalid(self.chrome.form_selection_maximum(maximum))
        return values

    @override
    def format(self, value: object) -> tuple[str, ...]:
        if value is None:
            return ()
        values = value if isinstance(value, list | tuple | set | frozenset) else (value,)
        selected: set[str] = set()
        for item in values:
            matching = {option.key for option in self.options if option.value == item}
            if matching:
                selected.update(matching)
            elif isinstance(item, str):
                selected.add(item)
        return tuple(option.key for option in self.options if option.key in selected)

    @override
    def format_attempted(self, raw: object) -> tuple[str, ...]:
        keys = raw if isinstance(raw, list | tuple) else (raw,)
        return tuple(option.key for option in self.options if option.key in keys)
