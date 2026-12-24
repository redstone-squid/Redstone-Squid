"""Compile form subclasses and bind their descriptors to submitted values."""

import inspect
from collections.abc import Awaitable, Iterable, Mapping
from copy import copy
from types import MappingProxyType
from typing import Any, ClassVar, Self

from squid_ui.content.text import TextLike
from squid_ui.interactions import ActionMode, InvalidSubmitEvent, SubmitEvent
from squid_ui.interactions.forms.fields import FieldValues, FormField
from squid_ui.interactions.forms.schema import FormIssue, FormSpec, FormValidationMode


class Form[ContextT = object](FieldValues):
    """Declare fields as class attributes and read their parsed values in form methods.

    For example, ``quantity = IntField(minimum=1)`` declares a required integer field.
    In validate or on_submit, ``self.quantity`` reads the submitted integer. On the
    class, the same attribute remains the field declaration for use in FieldError.

    Constructor values are raw prefills, not parsed values. Reading a field that has not
    parsed raises FieldNotReadyError. Missing optional values follow the field's contract:
    usually None, but False for BoolField and an empty tuple for MultiChoiceField.
    Validation runs after parsing; the frontend dispatches to on_submit or on_invalid.
    Each of these methods runs on its own copy of the form, so attributes assigned to self
    do not carry over to the next one.
    """

    title: ClassVar[TextLike] = "Form"
    validation: ClassVar[FormValidationMode] = FormValidationMode.RETRY
    action_mode: ClassVar[ActionMode] = ActionMode.EXCLUSIVE
    _form_fields: ClassVar[tuple[tuple[str, FormField[Any, Any]], ...]] = ()

    def __init_subclass__(cls, **kwargs: object) -> None:
        super().__init_subclass__(**kwargs)
        declarations: dict[str, FormField[Any, Any]] = {}
        for base in reversed(cls.__mro__):
            for name, value in vars(base).items():
                if isinstance(value, FormField):
                    declarations[name] = value
                elif name in declarations:
                    del declarations[name]
        cls._form_fields = tuple(declarations.items())

    def __init__(self, **prefill: object) -> None:
        fields = dict(self._form_fields)
        unknown = set(prefill) - set(fields)
        if unknown:
            message = f"unknown form fields: {sorted(unknown)!r}"
            raise TypeError(message)
        self._values: dict[str, Any] = {}
        self._prefill: dict[str, object] = {}
        for name, field in self._form_fields:
            if name in prefill:
                self._prefill[name] = prefill[name]
            elif field.default is not None:
                self._prefill[name] = field.default

    @property
    def prefill(self) -> Mapping[str, object]:
        """Raw initial values, keyed by attribute name; these have not been parsed."""
        return MappingProxyType(self._prefill)

    @classmethod
    def from_submission[EventContextT](cls, event: SubmitEvent[EventContextT]) -> Self:
        """Bind an event with no reported errors to a new form instance.

        This does not parse or validate again. The caller must supply values already
        evaluated against this form's schema.
        """
        if event.errors:
            message = "Cannot bind an invalid submission as a validated form"
            raise ValueError(message)
        return cls().bound(event.values)

    def spec(self) -> FormSpec[ContextT]:
        """Compile this instance's declarations and raw prefills."""
        fields = tuple(field.bind(name) for name, field in self._form_fields)
        prefill = {
            field.key: self._prefill[name]
            for (name, _declaration), field in zip(self._form_fields, fields, strict=True)
            if name in self._prefill
        }
        return FormSpec(
            self.title,
            fields,
            prefill,
            validator=self._validate_values,
            validation=self.validation,
            on_invalid=self._invalid,
            on_submit=self._submit,
            mode=self.action_mode,
        )

    def bound(self, values: Mapping[str, object]) -> Self:
        """Return a copy that reads parsed ``values`` and shares every other attribute.

        One form can serve overlapping submissions, so each needs its own answers.
        """
        form = copy(self)
        form._values = {}
        for name, declaration in self._form_fields:
            key = declaration.key or name
            if key in values:
                setattr(form, name, values[key])
        return form

    async def _validate_values(self, values: Mapping[str, object]) -> Iterable[FormIssue]:
        result = self.bound(values).validate()
        return await result if inspect.isawaitable(result) else result

    async def _submit(self, event: SubmitEvent[ContextT]) -> None:
        if event.errors:
            message = "Invalid submissions must use on_invalid"
            raise ValueError(message)
        await self.bound(event.values).on_submit(event)

    async def _invalid(self, event: InvalidSubmitEvent[ContextT]) -> None:
        await self.bound(event.values).on_invalid(event)

    async def on_invalid(self, event: InvalidSubmitEvent[ContextT]) -> None:
        """Handle an invalid attempt; the default offers a retry with the attempted input."""
        await event.retry()

    def validate(self) -> Iterable[FormIssue] | Awaitable[Iterable[FormIssue]]:
        """Return cross-field errors after every field has parsed successfully."""
        return ()

    async def on_submit(self, event: SubmitEvent[ContextT]) -> None:
        """Handle a submission after parsing and cross-field validation succeed."""
