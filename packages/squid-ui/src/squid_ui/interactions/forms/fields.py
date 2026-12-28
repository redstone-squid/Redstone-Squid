"""Portable field declarations, descriptor access and extension values."""

from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from dataclasses import field as dataclass_field
from datetime import date, time
from typing import Any, ClassVar, Literal, NoReturn, Self, cast, overload

from squid_i18n import source_text
from squid_ui.chrome import Chrome
from squid_ui.chrome import default as default_chrome
from squid_ui.content.text import Text, TextLike
from squid_ui.errors import SquidUiError


class FieldNotReadyError(SquidUiError, RuntimeError):
    """A form field was read before its submitted value parsed successfully."""


class FormValueError(SquidUiError, ValueError):
    """A user-correctable parse failure, converted to :class:`FieldError`.

    The one failure boundary :meth:`FormSpec.evaluate` treats as validation. Anything else a
    field raises is a bug, and propagates to the mount's error hook rather than being shown to
    the reader as if they had typed something wrong.
    """

    def __init__(self, message: TextLike) -> None:
        self.message = Text(message)
        super().__init__(source_text(message, format="plain"))


def _check_bounds[T: (int, float, date, time)](minimum: T | None, maximum: T | None) -> None:
    if minimum is not None and maximum is not None and minimum > maximum:
        message = "Field minimum cannot exceed maximum"
        raise ValueError(message)


def _check_integer_bounds(minimum: int | None, maximum: int | None, *, allow_none: bool = True) -> None:
    for bound in (minimum, maximum):
        if allow_none and bound is None:
            continue
        if isinstance(bound, bool) or not isinstance(bound, int):
            message = "Field bounds must be integers"
            raise TypeError(message)
    _check_bounds(minimum, maximum)


def _invalid(message: TextLike) -> NoReturn:
    raise FormValueError(message)


type PrefillValue = str | tuple[str, ...] | bool | int | float | None
"""Scalar or selected-key values accepted by adapters when prefilling a control."""


def _prefill(value: object) -> PrefillValue:
    """Return a supported scalar or tuple of string keys; unsupported stored values become None."""
    if value is None or isinstance(value, str | bool | int | float):
        return value
    if isinstance(value, tuple) and all(isinstance(item, str) for item in value):
        return cast(tuple[str, ...], value)
    return None


class FieldValues:
    """The parsed values addressed by form field descriptors."""

    _values: dict[str, Any]

    def _value(self, name: str) -> Any:
        if name not in self._values:
            message = f"Form field {name!r} has no parsed value"
            raise FieldNotReadyError(message)
        return self._values[name]


@dataclass(frozen=True, slots=True)
class FormField[ValueT, RequiredT: bool = bool](ABC):
    """One typed value in a portable form schema.

    The same object can be used dynamically in :class:`FormSpec` or as a descriptor on
    :class:`Form`. Descriptor fields acquire their key and fallback label from the attribute
    name when the class compiles its schema.
    """

    chrome: Chrome = dataclass_field(default=default_chrome, kw_only=True)
    label: TextLike | None = None
    key: str = ""
    description: TextLike | None = None
    required: RequiredT = cast(RequiredT, True)  # noqa: FBT003 -- the cast preserves the generic constructor default.
    default: ValueT | None = None
    _name: str = dataclass_field(default="", init=False, repr=False, compare=False)
    _declaration: object | None = dataclass_field(default=None, repr=False, compare=False)

    def __set_name__(self, owner: type[FieldValues], name: str) -> None:
        del owner
        object.__setattr__(self, "_name", name)

    @overload
    def __get__(self, instance: None, owner: type[FieldValues]) -> Self: ...

    @overload
    def __get__(self: FormField[ValueT, Literal[True]], instance: FieldValues, owner: type[FieldValues]) -> ValueT: ...

    @overload
    def __get__(self, instance: FieldValues, owner: type[FieldValues]) -> ValueT | None: ...

    # A field held by another field, such as an extension fallback, is stored rather than
    # declared on a Form, so reading it returns the field itself.
    @overload
    def __get__(self, instance: FormField[Any, Any], owner: type[FormField[Any, Any]]) -> Self: ...

    def __get__(
        self, instance: FieldValues | FormField[Any, Any] | None, owner: type[FieldValues] | type[FormField[Any, Any]]
    ) -> Self | ValueT | None:
        del owner
        if not isinstance(instance, FieldValues):
            return self
        return instance._value(self._name)

    def __set__(self, instance: FieldValues, value: ValueT | None) -> None:
        if value is None and self.required:
            message = f"Required form field {self._name!r} cannot contain None"
            raise ValueError(message)
        instance._values[self._name] = value

    def chrome_for(self, host: Chrome | None) -> Chrome:
        """Use host labels unless the field declares its own."""
        return host if host is not None and self.chrome is default_chrome else self.chrome

    def bind(self, name: str) -> Self:
        """Fill descriptor-derived schema metadata without mutating the declaration."""
        label = self.label if self.label is not None else name.replace("_", " ").capitalize()
        return replace(self, key=self.key or name, label=label, _declaration=self._declaration or self)

    @abstractmethod
    def parse(self, raw: object) -> ValueT | None:
        """Parse one submitted adapter value.

        Raise :class:`FormValueError` for anything the reader can correct. Every other
        exception is a programmer error and is left to propagate.
        """

    def format(self, value: object) -> PrefillValue:
        """Convert a stored value back to an adapter-neutral prefill value.

        Takes `object` rather than `ValueT | None` because prefills reach this from untyped
        stores and round-tripped payloads; every override narrows with `isinstance` before
        touching the value and leaves the rest to `_prefill`.
        """
        return _prefill(value)

    def changed(self, raw: object, original: object) -> bool:
        """Compare control input before parsing can strip whitespace or convert units."""
        initial = self.format(original)
        if self._missing(raw):
            return not self._missing(initial)
        submitted = self.format_attempted(raw)
        if submitted is None:
            # Uploads, for example, can be submitted but never prefilled.
            return True
        if isinstance(initial, int | float):
            return str(submitted) != str(initial)
        return submitted != initial

    def format_attempted(self, raw: object) -> PrefillValue:
        """Restore a submitted control value for a retry."""
        return self.format(raw)

    @property
    def requires_input(self) -> bool:
        """Whether the input control must supply a value for this field to parse."""
        return self.required

    def _missing(self, raw: object) -> bool:
        return raw is None or raw == "" or raw == () or raw == []

    def _optional(self, raw: object) -> bool:
        if not self._missing(raw):
            return False
        if self.requires_input:
            _invalid(self.chrome.form_required)
        return True


@dataclass(frozen=True, slots=True)
class UploadedFile:
    """Portable metadata and byte access for a frontend upload."""

    name: str
    media_type: str
    size: int
    url: str
    read: Callable[[], Awaitable[bytes]] = dataclass_field(repr=False, compare=False)


@dataclass(frozen=True, slots=True)
class ExtensionField[ValueT, RequiredT: bool = bool](FormField[ValueT, RequiredT]):
    """A frontend-specific field with an optional portable fallback."""

    fallback: FormField[ValueT, Any] | None = None
    """A portable field to present instead when the frontend lacks ``capability``."""
    capability: ClassVar[str] = ""
