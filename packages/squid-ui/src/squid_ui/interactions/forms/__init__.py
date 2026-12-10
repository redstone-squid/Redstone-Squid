"""Declare forms and turn submitted control values into typed application values.

A FormSpec lists fields, initial values, and optional cross-field validation. The
frontend presents it using its own controls, then calls evaluate to parse a submission.
The result retains both parsed values and attempted input so invalid entries can be
shown again without losing what the reader typed.

Subclass Form to declare fields as class attributes and handle submissions in methods.
Its spec method builds the same FormSpec; after parsing, the attributes expose typed
values for validate and on_submit. The frontend owns presentation and retry handling.
"""

import inspect
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from dataclasses import field as dataclass_field
from enum import StrEnum
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, ClassVar, Self

from squid_ui.chrome import Chrome
from squid_ui.content.temporal import AmbiguousTimeMode, NonexistentTimeMode
from squid_ui.content.text import Text, TextLike
from squid_ui.errors import LayoutInvariantError
from squid_ui.interactions import ActionMode, InvalidSubmitEvent, SubmitEvent
from squid_ui.interactions.forms.choices import ChoiceField, ChoiceOption, MultiChoiceField
from squid_ui.interactions.forms.fields import (
    ExtensionField,
    FieldNotReadyError,
    FieldValues,
    FormField,
    FormValueError,
    PrefillValue,
    UploadedFile,
)
from squid_ui.interactions.forms.scalars import BoolField, FloatField, IntField, ScaleField, TextAreaField, TextField
from squid_ui.interactions.forms.temporal import DateField, DateTimeField, DurationField, TimeField, ZonedDateTimeField

if TYPE_CHECKING:
    from squid_ui.runtime.histories import History


@dataclass(frozen=True, slots=True, init=False)
class FieldError:
    """One validation message associated with one or more field declarations."""

    fields: tuple[FormField[Any, Any], ...]
    message: TextLike

    def __init__(self, *fields: FormField[Any, Any], message: TextLike) -> None:
        if not fields or any(not isinstance(field, FormField) for field in fields):
            error = "FieldError requires one or more form fields"
            raise TypeError(error)
        unique = tuple({id(field): field for field in fields}.values())
        object.__setattr__(self, "fields", unique)
        object.__setattr__(self, "message", Text(message))


@dataclass(frozen=True, slots=True)
class FormError:
    """A validation error concerning the form as a whole."""

    message: TextLike


type FormIssue = FieldError | FormError


class FormValidationMode(StrEnum):
    """What happens after a submitted form fails validation."""

    RETRY = "retry"
    ACCEPT_AND_MARK = "accept_and_mark"


@dataclass(frozen=True, slots=True)
class FormText:
    """Static text placed in a form's declaration order."""

    content: TextLike


@dataclass(frozen=True, slots=True)
class FormResult:
    """Parsed values, original attempted input, and errors from one submission.

    The values mapping contains only fields that parsed successfully. The attempted
    mapping retains raw input, including invalid values, so the frontend can prefill a retry.
    """

    values: Mapping[str, object]
    attempted: Mapping[str, object]
    errors: tuple[FormIssue, ...] = ()


type FormValidator = Callable[
    [Mapping[str, object]],
    Iterable[FormIssue] | Awaitable[Iterable[FormIssue]],
]
type SubmitHandler[ContextT = object] = Callable[[SubmitEvent[ContextT]], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class FormSpec[ContextT = object]:
    """Fields, validation rules, and submission handling for one form.

    Each field needs a unique key for submitted values and a label for display.
    The items sequence preserves display order, including static FormText between fields. Prefills
    override field defaults and are formatted for controls; they are not parsed until
    submission. evaluate parses each field before running the cross-field validator.
    A spec needs ``on_submit`` before it can be presented; see ``FormSpec.of``.
    """

    title: TextLike
    items: tuple[FormField[Any, Any] | FormText, ...]
    prefill: Mapping[str, object] = dataclass_field(default_factory=dict)
    validator: FormValidator | None = dataclass_field(default=None, repr=False, compare=False)
    validation: FormValidationMode = FormValidationMode.RETRY
    on_invalid: Callable[[InvalidSubmitEvent[ContextT]], Awaitable[None]] | None = dataclass_field(
        default=None, repr=False, compare=False
    )
    on_submit: SubmitHandler[ContextT] | None = dataclass_field(default=None, repr=False)
    mode: ActionMode = ActionMode.EXCLUSIVE
    """How the submission's action runs alongside others on the same message."""

    @staticmethod
    def of[FormContextT](
        form: FormSpec[FormContextT] | Form[FormContextT],
        *,
        on_submit: SubmitHandler[FormContextT] | None = None,
        mode: ActionMode | None = None,
    ) -> FormSpec[FormContextT]:
        """Return a presentable spec for either authoring style, applying any overrides.

        A Form instance supplies its own on_submit, so passing one as well is an error.
        A FormSpec without a handler needs ``on_submit``.
        """
        if isinstance(form, Form):
            if on_submit is not None:
                message = "a Form instance owns its on_submit method"
                raise TypeError(message)
            spec = form.spec()
        else:
            spec = form
        # Keep the instance when nothing changes, so comparing it with a prepared spec stays cheap.
        if (on_submit is not None and on_submit is not spec.on_submit) or (mode is not None and mode is not spec.mode):
            spec = replace(spec, on_submit=on_submit or spec.on_submit, mode=mode or spec.mode)
        if spec.on_submit is None:
            message = "presenting a FormSpec requires on_submit"
            raise TypeError(message)
        return spec

    def __post_init__(self) -> None:
        normalized = tuple(self.items)
        fields = tuple(item for item in normalized if isinstance(item, FormField))
        if not fields:
            message = "FormSpec needs at least one field"
            raise ValueError(message)
        keys = [field.key for field in fields]
        if any(not key for key in keys):
            message = "FormSpec fields need explicit keys"
            raise ValueError(message)
        if len(set(keys)) != len(keys):
            message = f"FormSpec field keys must be unique: {keys!r}"
            raise ValueError(message)
        if any(field.label is None for field in fields):
            message = "FormSpec fields need labels"
            raise ValueError(message)
        unknown = set(self.prefill) - set(keys)
        if unknown:
            message = f"FormSpec prefill contains unknown keys: {sorted(unknown)!r}"
            raise ValueError(message)
        object.__setattr__(self, "items", normalized)
        object.__setattr__(self, "prefill", MappingProxyType(dict(self.prefill)))

    @property
    def field_keys(self) -> tuple[str, ...]:
        """The submitted keys this schema parses, in declaration order."""
        return tuple(field.key for field in self.items if isinstance(field, FormField))

    async def evaluate(self, attempted: Mapping[str, object], *, chrome: Chrome | None = None) -> FormResult:
        """Parse all declared fields and return successful values alongside any validation issues.

        Only FormValueError becomes a field issue; unexpected parser exceptions propagate.
        Cross-field validation runs only if every field parsed. Missing keys are passed as
        None, while unknown keys remain in attempted but do not enter parsed values.
        Supply chrome to override built-in parse messages for this submission.
        """
        raw = MappingProxyType(dict(attempted))
        values: dict[str, object] = {}
        errors: list[FormIssue] = []
        for field in self.items:
            if not isinstance(field, FormField):
                continue
            try:
                parser = replace(field, chrome=chrome) if chrome is not None else field
                values[field.key] = parser.parse(raw.get(field.key))
            except FormValueError as error:
                errors.append(FieldError(field, message=error.message))
        if not errors and self.validator is not None:
            validated = self.validator(MappingProxyType(values))
            issues = await validated if inspect.isawaitable(validated) else validated
            for issue in issues:
                if isinstance(issue, FieldError):
                    resolved: list[FormField[Any, Any]] = []
                    for reference in issue.fields:
                        matched = next(
                            (
                                item
                                for item in self.items
                                if isinstance(item, FormField) and (reference is item or reference is item._declaration)
                            ),
                            None,
                        )
                        if matched is None:
                            message = "FieldError references a field outside this form"
                            raise ValueError(message)
                        resolved.append(matched)
                    issue = FieldError(*resolved, message=issue.message)
                errors.append(issue)
        return FormResult(MappingProxyType(values), raw, tuple(errors))

    def prefill_for(self, field: FormField[Any, Any]) -> PrefillValue:
        """Return the serialized prefill for one field."""
        value = self.prefill.get(field.key, field.default)
        return field.format(value)

    def with_prefill(self, values: Mapping[str, object]) -> FormSpec[ContextT]:
        """Return the same schema seeded with one attempted submission."""
        known = {field.key for field in self.items if isinstance(field, FormField)}
        return replace(self, prefill={key: value for key, value in values.items() if key in known})

    def adapt(self, capabilities: frozenset[str], *, maximum_fields: int | None = None) -> FormSpec[ContextT]:
        """Replace unsupported extension fields with one declared fallback.

        The optional component budget counts all items, including static FormText. Missing
        fallbacks raise LayoutInvariantError. Fallbacks retain the original key and field
        reference so cross-field validation can still identify the declaration.
        """
        if maximum_fields is not None and len(self.items) > maximum_fields:
            message = f"form has {len(self.items)} components; target permits 1-{maximum_fields}"
            raise LayoutInvariantError(message)
        adapted: list[FormField[Any, Any] | FormText] = []
        for field in self.items:
            if isinstance(field, FormText):
                adapted.append(field)
                continue
            if not isinstance(field, ExtensionField) or field.capability in capabilities:
                adapted.append(field)
                continue
            declared = field.fallback
            if declared is None:
                message = f"form field {field.key!r} requires unsupported capability {field.capability!r}"
                raise LayoutInvariantError(message)
            fallback = declared.bind(field.key)
            adapted.append(
                replace(
                    fallback,
                    key=field.key,
                    label=fallback.label if fallback.label is not None else field.label,
                    description=fallback.description if fallback.description is not None else field.description,
                    _declaration=field._declaration or field,
                )
            )
        return replace(self, items=tuple(adapted))


class Form[ContextT = object](FieldValues):
    """Declare fields as class attributes and read their parsed values in form methods.

    For example, ``quantity = IntField(minimum=1)`` declares a required integer field.
    In validate or on_submit, ``self.quantity`` reads the submitted integer. On the
    class, the same attribute remains the field declaration for use in FieldError.

    Constructor values are raw prefills, not parsed values. Reading a field that has not
    parsed raises FieldNotReadyError. Missing optional values follow the field's contract:
    usually None, but False for BoolField and an empty tuple for MultiChoiceField.
    Validation runs after parsing; the frontend dispatches to on_submit or on_invalid.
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
        form = cls()
        form._bind(event.values)
        return form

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

    def _bind(self, values: Mapping[str, object]) -> None:
        self._values.clear()
        for name, declaration in self._form_fields:
            key = declaration.key or name
            if key in values:
                setattr(self, name, values[key])

    async def _validate_values(self, values: Mapping[str, object]) -> Iterable[FormIssue]:
        self._bind(values)
        result = self.validate()
        return await result if inspect.isawaitable(result) else result

    async def _submit(self, event: SubmitEvent[ContextT]) -> None:
        if event.errors:
            message = "Invalid submissions must use on_invalid"
            raise ValueError(message)
        self._bind(event.values)
        await self.on_submit(event)

    async def _invalid(self, event: InvalidSubmitEvent[ContextT]) -> None:
        self._bind(event.values)
        await self.on_invalid(event)

    async def on_invalid(self, event: InvalidSubmitEvent[ContextT]) -> None:
        """Handle an invalid attempt; the default offers a retry with the attempted input."""
        await event.retry()

    def validate(self) -> Iterable[FormIssue] | Awaitable[Iterable[FormIssue]]:
        """Return cross-field errors after every field has parsed successfully."""
        return ()

    async def on_submit(self, event: SubmitEvent[ContextT]) -> None:
        """Handle a submission after parsing and cross-field validation succeed."""


@dataclass(frozen=True, slots=True)
class FormBinding[ContextT = object]:
    """One render's answer for a form key: what to present, and what to do with it.

    Declared by a `FormTrigger` and carried through planning so a frontend can resolve the
    newest one. A form presented ad hoc from a handler has no render-time binding, and so
    nothing newer to be rebased onto.
    """

    key: str
    spec: FormSpec[ContextT]
    """A presentable spec: one with ``on_submit``."""
    label: TextLike = ""
    record: History | None = None

    unavailable: TextLike | None = None
    """Reject a rebased submission with this notice if its current binding disappeared.

    None keeps the original form submittable after its trigger is removed.
    """

    @property
    def on_submit(self) -> SubmitHandler[ContextT]:
        handler = self.spec.on_submit
        assert handler is not None, "bindings hold presentable specs"
        return handler

    @property
    def mode(self) -> ActionMode:
        return self.spec.mode


type FormLike[ContextT = object] = FormSpec[ContextT] | Form[ContextT]
"""Either authoring style; ``FormSpec.of`` turns one into a presentable spec."""


__all__ = [
    "AmbiguousTimeMode",
    "BoolField",
    "ChoiceField",
    "ChoiceOption",
    "DateField",
    "DateTimeField",
    "DurationField",
    "ExtensionField",
    "FieldError",
    "FieldNotReadyError",
    "FloatField",
    "Form",
    "FormBinding",
    "FormError",
    "FormField",
    "FormIssue",
    "FormLike",
    "FormResult",
    "FormSpec",
    "FormText",
    "FormValidationMode",
    "FormValidator",
    "FormValueError",
    "IntField",
    "MultiChoiceField",
    "NonexistentTimeMode",
    "PrefillValue",
    "ScaleField",
    "SubmitHandler",
    "TextAreaField",
    "TextField",
    "TimeField",
    "UploadedFile",
    "ZonedDateTimeField",
]
