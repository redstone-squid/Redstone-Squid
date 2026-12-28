"""Declare forms and turn submitted control values into typed application values.

A FormSpec lists fields, initial values, and optional cross-field validation. The
frontend presents it using its own controls, then calls evaluate to parse a submission.
The result retains both parsed values and attempted input so invalid entries can be
shown again without losing what the reader typed.

Subclass Form to declare fields as class attributes and handle submissions in methods.
Its spec method builds the same FormSpec; after parsing, the attributes expose typed
values for validate and on_submit. The frontend owns presentation and retry handling.
"""

from squid_ui.content.temporal import AmbiguousTimeMode, NonexistentTimeMode
from squid_ui.interactions import ActionMode, InvalidSubmitEvent, SubmitEvent
from squid_ui.interactions.forms.choices import ChoiceField, ChoiceOption, MultiChoiceField
from squid_ui.interactions.forms.declarations import Form
from squid_ui.interactions.forms.fields import (
    ExtensionField,
    FieldNotReadyError,
    FormField,
    FormValueError,
    PrefillValue,
    UploadedFile,
)
from squid_ui.interactions.forms.scalars import (
    BoolField,
    ColorField,
    FloatField,
    IntField,
    ScaleField,
    TextAreaField,
    TextField,
    TextParts,
)
from squid_ui.interactions.forms.schema import (
    FieldError,
    FormBinding,
    FormError,
    FormIssue,
    FormResult,
    FormSpec,
    FormText,
    FormValidationMode,
    FormValidator,
    SubmitHandler,
)
from squid_ui.interactions.forms.temporal import DateField, DateTimeField, DurationField, TimeField, ZonedDateTimeField

type FormLike[ContextT = object] = FormSpec[ContextT] | Form[ContextT]
"""Either authoring style; ``FormSpec.of`` turns one into a presentable spec."""


__all__ = [
    "ActionMode",
    "AmbiguousTimeMode",
    "BoolField",
    "ChoiceField",
    "ChoiceOption",
    "ColorField",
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
    "InvalidSubmitEvent",
    "MultiChoiceField",
    "NonexistentTimeMode",
    "PrefillValue",
    "ScaleField",
    "SubmitEvent",
    "SubmitHandler",
    "TextAreaField",
    "TextField",
    "TextParts",
    "TimeField",
    "UploadedFile",
    "ZonedDateTimeField",
]
