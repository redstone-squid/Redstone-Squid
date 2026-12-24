"""Portable form schemas and descriptor compilation."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, timezone
from typing import Any, ClassVar, override
from zoneinfo import ZoneInfo

import pytest

import squid_ui as ui
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.limits import LIMITS, V2Limits
from squid_ui.ext.discord.planning.discord import components_v2_target
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.planning.target import AdapterProfile


def _target(name: str, *, capabilities: frozenset[str] = frozenset(), limits: V2Limits = LIMITS):
    """A V2 target whose adapter supplies exactly `capabilities` and no extensions.

    Capabilities that are not Discord protocol facts belong to the adapter axis, which is
    what lets a test vary them without inventing a dialect.
    """
    return components_v2_target(AdapterProfile(DiscordAdapter, name, ">=1", capabilities=capabilities), limits=limits)


class ProfileForm(ui.forms.Form):
    title = "Edit profile"
    name = ui.forms.TextField(minimum=2)
    age = ui.forms.IntField(label="Age", minimum=13)
    public = ui.forms.BoolField(label="Public", default=False)

    def __init__(self, **prefill: object) -> None:
        super().__init__(**prefill)
        self.validated: list[object] = []

    @override
    def validate(self):
        self.validated.append(self.name)
        return (ui.forms.FormError("Name and age cannot match."),) if self.name == str(self.age) else ()


def test_descriptor_form_compiles_keys_labels_and_prefill() -> None:
    form = ProfileForm(name="Ada", age=36)

    spec = form.spec()
    fields = [item for item in spec.items if isinstance(item, ui.forms.FormField)]

    assert spec.title == "Edit profile"
    assert [field.key for field in fields] == ["name", "age", "public"]
    assert [field.label for field in fields] == ["Name", "Age", "Public"]
    assert spec.prefill == {"name": "Ada", "age": 36, "public": False}


def _multi_choice(
    *, required: bool = True, minimum: int = 0, maximum: int | None = None
) -> ui.forms.MultiChoiceField[int, Any]:
    return ui.forms.MultiChoiceField[int, Any](
        key="values",
        label="Values",
        options=(
            ui.forms.ChoiceOption("one", "One", 1),
            ui.forms.ChoiceOption("two", "Two", 2),
            ui.forms.ChoiceOption("three", "Three", 3),
        ),
        required=required,
        minimum=minimum,
        maximum=maximum,
    )


async def test_parse_errors_are_field_errors_and_gate_cross_field_validation() -> None:
    form = ProfileForm()
    spec = form.spec()

    failed = await spec.evaluate({"name": "A", "age": "young", "public": False})

    assert isinstance(spec.items[0], ui.forms.FormField)
    assert isinstance(spec.items[1], ui.forms.FormField)
    assert tuple(error.fields for error in failed.errors if isinstance(error, ui.forms.FieldError)) == (
        (spec.items[0],),
        (spec.items[1],),
    )
    assert [ui.text.source_text(error.message) for error in failed.errors] == [
        "Enter at least 2 characters.",
        "Enter a whole number.",
    ]
    assert form.validated == []

    valid = await spec.evaluate({"name": "Ada", "age": "36", "public": True})
    assert valid.errors == ()
    assert valid.values == {"name": "Ada", "age": 36, "public": True}
    assert form.validated == ["Ada"]


@pytest.mark.parametrize(
    ("field", "raw", "expected"),
    [
        (ui.forms.FloatField(key="value", label="Value"), "1.5", 1.5),
        (ui.forms.DurationField(key="value", label="Value"), "2h", 7200),
        (ui.forms.ColorField(key="value", label="Value"), "#3498db", 0x3498DB),
        (ui.forms.ColorField(key="value", label="Value"), 0, 0),
        (ui.forms.DateField(key="value", label="Value"), "2026-08-21", date(2026, 8, 21)),
        (
            ui.forms.ChoiceField(
                key="value",
                label="Value",
                options=(ui.forms.ChoiceOption("one", "One", 1), ui.forms.ChoiceOption("two", "Two", 2)),
            ),
            "two",
            2,
        ),
    ],
)
async def test_typed_fields_parse_portable_values(field, raw, expected) -> None:
    result = await ui.forms.FormSpec("Typed", (field,)).evaluate({"value": raw})

    assert result.errors == ()
    assert result.values["value"] == expected


@pytest.mark.parametrize(
    ("field", "raw", "expected"),
    [
        (ui.forms.TimeField(key="value", label="Value"), "14:30", time(14, 30)),
        (
            ui.forms.DateTimeField(key="value", label="Value"),
            "2026-08-22 14:30",
            datetime(2026, 8, 22, 14, 30, tzinfo=UTC),
        ),
        (
            ui.forms.DateTimeField(key="value", label="Value", timezone=timezone(timedelta(hours=2))),
            "2026-08-22T14:30",
            datetime(2026, 8, 22, 14, 30, tzinfo=timezone(timedelta(hours=2))),
        ),
    ],
)
async def test_temporal_fields_parse_portable_values(field, raw, expected) -> None:
    result = await ui.forms.FormSpec("Temporal", (field,)).evaluate({"value": raw})

    assert result.errors == ()
    assert result.values["value"] == expected


async def test_datetime_field_rejects_ambiguous_local_time_by_default() -> None:
    field = ui.forms.DateTimeField(key="value", label="Value", timezone=ZoneInfo("America/New_York"))

    result = await ui.forms.FormSpec("Temporal", (field,)).evaluate({"value": "2026-11-01 01:30"})

    assert "occurs twice" in ui.text.source_text(result.errors[0].message)


async def test_datetime_field_rejects_nonexistent_local_time_by_default() -> None:
    field = ui.forms.DateTimeField(key="value", label="Value", timezone=ZoneInfo("America/New_York"))

    result = await ui.forms.FormSpec("Temporal", (field,)).evaluate({"value": "2026-03-08 02:30"})

    assert "does not exist" in ui.text.source_text(result.errors[0].message)


def test_zoned_datetime_field_prefill_round_trips_exact_overlap() -> None:
    field = ui.forms.ZonedDateTimeField(timezone="America/New_York")
    value = ui.temporal.ZonedDateTime(datetime(2026, 11, 1, 6, 30, tzinfo=UTC), "America/New_York")

    prefill = field.format(value)

    assert prefill == "2026-11-01T01:30:00-05:00"
    assert field.parse(prefill) == value


@pytest.mark.parametrize(("keys", "checked"), [([], False), (["true"], True), ((), False), (("true",), True)])
def test_checkbox_selection_round_trips_native_values(keys: object, checked: bool) -> None:
    field = ui.forms.BoolField()

    assert field.parse(keys) is checked
    assert field.format_attempted(keys) is checked


@pytest.mark.parametrize(
    ("field", "raw", "message"),
    [
        (_multi_choice(required=False), ["missing"], "available options"),
        (_multi_choice(required=False, minimum=2), ["one"], "at least 2"),
        (_multi_choice(required=False, maximum=1), ["one", "two"], "no more than 1"),
        (_multi_choice(), [], "required"),
    ],
)
async def test_multi_choice_reports_unknown_cardinality_and_required_errors(field, raw, message) -> None:
    result = await ui.forms.FormSpec("Many", (field,)).evaluate({"values": raw})

    assert len(result.errors) == 1
    assert message in ui.text.source_text(result.errors[0].message)


def test_multi_choice_prefill_round_trips_typed_values_and_keys() -> None:
    field = _multi_choice(required=False)

    assert field.format((3, 1)) == ("one", "three")
    assert field.format(["two", "one"]) == ("one", "two")


async def _submitted(event: ui.SubmitEvent) -> None: ...


@dataclass(frozen=True, slots=True)
class NativeOnlyField(ui.forms.ExtensionField[str]):
    capability: ClassVar[str] = "forms.native-only"

    @override
    def parse(self, raw: object) -> str | None:
        return None if raw is None else str(raw)


def test_extension_field_uses_its_portable_fallback() -> None:
    target = _target("html")
    spec = ui.forms.FormSpec(
        "Native",
        (
            NativeOnlyField(
                key="native",
                label="Native",
                fallback=ui.forms.TextField(label="Native id"),
            ),
        ),
    )

    result = ui.planning.plan(ui.form_trigger("Open form", spec, key="native", on_submit=_submitted), target=target)

    assert isinstance(result.scene.expect_body(discord_scene.ComponentsV2).children[0], discord_scene.Row)


@dataclass(frozen=True, slots=True)
class BrokenField(ui.forms.FormField[str]):
    """A field with a bug in its parser, as opposed to input a reader can correct."""

    @override
    def parse(self, raw: object) -> str | None:
        return raw.no_such_attribute  # type: ignore[attr-defined]


async def test_a_bug_in_a_field_propagates_instead_of_becoming_a_field_error() -> None:
    spec = ui.forms.FormSpec("Broken", (BrokenField(key="broken", label="Broken"),))

    with pytest.raises(AttributeError):
        await spec.evaluate({"broken": "value"})


def test_scale_field_parses_a_picked_point_and_a_typed_one() -> None:
    field = ui.forms.ScaleField(key="score", label="Score")

    assert field.parse("3") == 3
    assert field.parse(5) == 5
    assert [option for option in field.points] == [1, 2, 3, 4, 5]


async def test_optional_blank_and_zero_are_distinct_parsed_values() -> None:
    class Values(ui.forms.Form):
        number = ui.forms.IntField(required=False)
        flag = ui.forms.BoolField()

    form = Values()
    with pytest.raises(ui.forms.FieldNotReadyError):
        _ = form.number
    blank = form.bound((await form.spec().evaluate({"number": "", "flag": False})).values)
    zero = form.bound((await form.spec().evaluate({"number": "0", "flag": False})).values)
    assert blank.number is None
    assert blank.flag is False
    assert zero.number == 0
