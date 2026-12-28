"""Portable schemas, presentation bindings and submission evaluation."""

import inspect
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from dataclasses import field as dataclass_field
from enum import StrEnum
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Protocol

from squid_ui.chrome import Chrome
from squid_ui.content.text import Text, TextLike
from squid_ui.errors import LayoutInvariantError
from squid_ui.interactions import ActionMode, InvalidSubmitEvent, SubmitEvent
from squid_ui.interactions.forms.fields import (
    ExtensionField,
    FormField,
    FormValueError,
    PrefillValue,
)

if TYPE_CHECKING:
    from squid_ui.runtime.histories import HistoryRecorder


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
    changes: Mapping[str, object] = dataclass_field(default_factory=dict)
    """Parsed answers that differ from the original controls, including explicit clears."""


type FormValidator = Callable[
    [Mapping[str, object]],
    Iterable[FormIssue] | Awaitable[Iterable[FormIssue]],
]
type SubmitHandler[ContextT = object] = Callable[[SubmitEvent[ContextT]], Awaitable[None]]


class _FormDeclaration[ContextT](Protocol):
    def spec(self) -> FormSpec[ContextT]: ...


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
    _retry: Mapping[str, object] | None = dataclass_field(default=None, kw_only=True, repr=False)

    @staticmethod
    def of[FormContextT](
        form: FormSpec[FormContextT] | _FormDeclaration[FormContextT],
        *,
        on_submit: SubmitHandler[FormContextT] | None = None,
        mode: ActionMode | None = None,
    ) -> FormSpec[FormContextT]:
        """Return a presentable spec for either authoring style, applying any overrides.

        A Form instance supplies its own on_submit, so passing one as well is an error.
        A FormSpec without a handler needs ``on_submit``.
        """
        if isinstance(form, FormSpec):
            spec = form
        else:
            if on_submit is not None:
                message = "a Form instance owns its on_submit method"
                raise TypeError(message)
            spec = form.spec()
        submit = spec.on_submit if on_submit is None else on_submit
        if submit is None:
            message = "presenting a FormSpec requires on_submit"
            raise TypeError(message)
        action_mode = spec.mode if mode is None else mode
        if submit is spec.on_submit and action_mode is spec.mode:
            return spec
        return replace(spec, on_submit=submit, mode=action_mode)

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
        Supply chrome for fields that use the built-in parse messages.
        """
        raw = MappingProxyType(dict(attempted))
        values: dict[str, object] = {}
        errors: list[FormIssue] = []
        for field in self.items:
            if not isinstance(field, FormField):
                continue
            try:
                labels = field.chrome_for(chrome)
                parser = field if labels is field.chrome else replace(field, chrome=labels)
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
        changes = {
            field.key: values[field.key]
            for field in self.items
            if isinstance(field, FormField)
            and field.key in values
            and field.changed(raw.get(field.key), self.prefill.get(field.key, field.default))
        }
        return FormResult(MappingProxyType(values), raw, tuple(errors), MappingProxyType(changes))

    def prefill_for(self, field: FormField[Any, Any]) -> PrefillValue:
        """Return the serialized prefill for one field."""
        if self._retry is not None:
            return field.format_attempted(self._retry.get(field.key))
        return field.format(self.prefill.get(field.key, field.default))

    def with_prefill(self, values: Mapping[str, object]) -> FormSpec[ContextT]:
        """Seed declared fields, using their defaults for any absent keys."""
        return replace(self, prefill={key: values[key] for key in self.field_keys if key in values}, _retry=None)

    def for_retry(self, result: FormResult) -> FormSpec[ContextT]:
        """Restore the attempted answers. Omitted controls stay empty on retry."""
        return replace(self, _retry=MappingProxyType({key: result.attempted.get(key) for key in self.field_keys}))

    def adapt(self, capabilities: frozenset[str], *, maximum_fields: int | None = None) -> FormSpec[ContextT]:
        """Replace unsupported extension fields with one declared fallback.

        The optional component budget counts all items, including static FormText. Missing
        fallbacks raise LayoutInvariantError. Fallbacks keep the original key, required
        flag and field reference. They can supply their own wording and default.
        """
        if maximum_fields is not None and len(self.items) > maximum_fields:
            message = f"form has {len(self.items)} components; target permits 1-{maximum_fields}"
            raise LayoutInvariantError(message)
        adapted = None
        for index, field in enumerate(self.items):
            if not isinstance(field, ExtensionField) or field.capability in capabilities:
                continue
            fallback = field.fallback
            if fallback is None:
                message = f"form field {field.key!r} requires unsupported capability {field.capability!r}"
                raise LayoutInvariantError(message)
            if adapted is None:
                adapted = list(self.items)
            adapted[index] = replace(
                fallback,
                chrome=fallback.chrome_for(field.chrome),
                key=field.key,
                label=fallback.label if fallback.label is not None else field.label,
                description=fallback.description if fallback.description is not None else field.description,
                required=field.required,
                default=fallback.default if fallback.default is not None else field.default,
                _declaration=field._declaration or field,
            )
        return self if adapted is None else replace(self, items=tuple(adapted))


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
    record: HistoryRecorder | None = None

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
