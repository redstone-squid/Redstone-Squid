"""Typed values selected by one or more option keys."""

from dataclasses import dataclass
from itertools import chain
from typing import Literal, override

from squid_ui.content.emoji import EmojiLike, normalize_emoji
from squid_ui.content.text import TextLike
from squid_ui.interactions.forms.fields import FormField, _check_integer_bounds, _invalid


@dataclass(frozen=True, slots=True)
class ChoiceOption[ValueT]:
    """One submitted key, reader-facing label, and typed value."""

    key: str
    label: TextLike
    value: ValueT
    description: TextLike | None = None
    emoji: EmojiLike | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.key, str) or not self.key:
            message = "ChoiceOption needs a nonempty string key. An empty string means no answer."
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
        if self.requires_input and any(option.value is None for option in self.options):
            message = "A required ChoiceField cannot use None as an option value"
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
        for option in self.options:
            if option.value == value:
                return option.key
        return self.format_attempted(value) if isinstance(value, str) else None

    @override
    def format_attempted(self, raw: object) -> str | None:
        if self._missing(raw):
            return None
        key = str(raw)
        return next((option.key for option in self.options if option.key == key), None)


@dataclass(frozen=True, slots=True)
class MultiChoiceField[ValueT, RequiredT: (Literal[True], Literal[False]) = Literal[True]](
    FormField[tuple[ValueT, ...], RequiredT]
):
    """Return the values of distinct selected keys in declaration order.

    Missing optional input returns an empty tuple. Required input must select
    at least one option. Equal values prefill one key per occurrence.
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
        _check_integer_bounds(self.minimum, maximum, allow_none=False)
        if self.requires_input and maximum < 1:
            message = "A required MultiChoiceField must allow at least one selection"
            raise ValueError(message)
        if self.minimum < 0 or maximum > len(self.options):
            message = "MultiChoiceField bounds must satisfy 0 <= minimum <= maximum <= len(options)"
            raise ValueError(message)

    @staticmethod
    def _submitted_keys(raw: object) -> set[str]:
        return {str(value) for value in raw} if isinstance(raw, list | tuple) else {str(raw)}

    @override
    def parse(self, raw: object) -> tuple[ValueT, ...]:
        if self._optional(raw):
            return ()
        selected = self._submitted_keys(raw)
        if isinstance(raw, list | tuple) and len(selected) != len(raw):
            _invalid(self.chrome.form_invalid_choices)
        values = tuple(option.value for option in self.options if option.key in selected)
        if len(values) != len(selected):
            _invalid(self.chrome.form_invalid_choices)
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
        cursor = 0
        for item in values:
            # Parsed values arrive in declaration order. Wrap for unordered
            # prefills and use a raw key only when no typed value matches.
            key = item if isinstance(item, str) else None
            for index in chain(range(cursor, len(self.options)), range(cursor)):
                option = self.options[index]
                if option.value == item:
                    key = option.key
                    if key not in selected:
                        cursor = index + 1
                        break
            if key is not None:
                selected.add(key)
        return tuple(option.key for option in self.options if option.key in selected)

    @override
    def format_attempted(self, raw: object) -> tuple[str, ...]:
        if self._missing(raw):
            return ()
        keys = self._submitted_keys(raw)
        return tuple(option.key for option in self.options if option.key in keys)
