"""Portable form schemas and descriptor compilation."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, timezone
from typing import Any, ClassVar, override
from zoneinfo import ZoneInfo

import pytest

import squid_ui as sl
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.limits import LIMITS, V2Limits
from squid_ui.ext.discord.planning.discord import components_v2_target
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.interactions import ActionMode
from squid_ui.planning.target import AdapterProfile


def _target(name: str, *, capabilities: frozenset[str] = frozenset(), limits: V2Limits = LIMITS):
    """A V2 target whose adapter supplies exactly `capabilities` and no extensions.

    Capabilities that are not Discord protocol facts belong to the adapter axis, which is
    what lets a test vary them without inventing a dialect.
    """
    return components_v2_target(AdapterProfile(DiscordAdapter, name, ">=1", capabilities=capabilities), limits=limits)


class ProfileForm(sl.forms.Form):
    title = "Edit profile"
    name = sl.forms.TextField(minimum=2)
    age = sl.forms.IntField(label="Age", minimum=13)
    public = sl.forms.BoolField(label="Public", default=False)

    def __init__(self, **prefill: object) -> None:
        super().__init__(**prefill)
        self.validations = 0

    @override
    def validate(self):
        self.validations += 1
        return (sl.forms.FormError("Name and age cannot match."),) if self.name == str(self.age) else ()


def test_descriptor_form_compiles_keys_labels_and_prefill() -> None:
    form = ProfileForm(name="Ada", age=36)

    spec = form.spec()
    fields = [item for item in spec.items if isinstance(item, sl.forms.FormField)]

    assert spec.title == "Edit profile"
    assert [field.key for field in fields] == ["name", "age", "public"]
    assert [field.label for field in fields] == ["Name", "Age", "Public"]
    assert spec.prefill == {"name": "Ada", "age": 36, "public": False}


def test_descriptor_schema_follows_python_attribute_resolution() -> None:
    class Base(sl.forms.Form):
        name = sl.forms.TextField(label="Base")

    class Left(Base):
        pass

    class Right(Base):
        name = sl.forms.TextField(label="Right")

    class Diamond(Left, Right):
        pass

    assert Diamond().spec().items == (Right.name.bind("name"),)

    class Hidden(Base):
        # A regular class attribute hides the descriptor on every descendant.
        name = None  # type: ignore[bad-override]

    class Descendant(Hidden):
        age = sl.forms.IntField()

    assert Descendant().spec().field_keys == ("age",)


def test_parallel_read_form_cannot_declare_history_recording() -> None:
    stack = sl.runtime.History()

    with pytest.raises(ValueError, match="nothing to record"):
        sl.form_trigger(
            "Inspect",
            ProfileForm(),
            key="inspect",
            mode=ActionMode.PARALLEL_READ,
            record=stack,
        )


def _multi_choice(
    *, required: bool = True, minimum: int = 0, maximum: int | None = None
) -> sl.forms.MultiChoiceField[int, Any]:
    return sl.forms.MultiChoiceField[int, Any](
        key="values",
        label="Values",
        options=(
            sl.forms.ChoiceOption("one", "One", 1),
            sl.forms.ChoiceOption("two", "Two", 2),
            sl.forms.ChoiceOption("three", "Three", 3),
        ),
        required=required,
        minimum=minimum,
        maximum=maximum,
    )


async def test_parse_errors_are_field_errors_and_gate_cross_field_validation() -> None:
    form = ProfileForm()
    spec = form.spec()

    failed = await spec.evaluate({"name": "A", "age": "young", "public": False})

    assert isinstance(spec.items[0], sl.forms.FormField)
    assert isinstance(spec.items[1], sl.forms.FormField)
    assert tuple(error.fields for error in failed.errors if isinstance(error, sl.forms.FieldError)) == (
        (spec.items[0],),
        (spec.items[1],),
    )
    assert [sl.text.source_text(error.message) for error in failed.errors] == [
        "Enter at least 2 characters.",
        "Enter a whole number.",
    ]
    assert form.validations == 0

    valid = await spec.evaluate({"name": "Ada", "age": "36", "public": True})
    assert valid.errors == ()
    assert valid.values == {"name": "Ada", "age": 36, "public": True}
    assert form.validations == 1


@pytest.mark.parametrize(
    ("field", "raw", "expected"),
    [
        (sl.forms.FloatField(key="value", label="Value"), "1.5", 1.5),
        (sl.forms.DurationField(key="value", label="Value"), "2h", 7200),
        (sl.forms.DateField(key="value", label="Value"), "2026-08-21", date(2026, 8, 21)),
        (
            sl.forms.ChoiceField(
                key="value",
                label="Value",
                options=(sl.forms.ChoiceOption("one", "One", 1), sl.forms.ChoiceOption("two", "Two", 2)),
            ),
            "two",
            2,
        ),
    ],
)
async def test_typed_fields_parse_portable_values(field, raw, expected) -> None:
    result = await sl.forms.FormSpec("Typed", (field,)).evaluate({"value": raw})

    assert result.errors == ()
    assert result.values["value"] == expected


@pytest.mark.parametrize(
    ("field", "raw", "expected"),
    [
        (sl.forms.TimeField(key="value", label="Value"), "14:30", time(14, 30)),
        (
            sl.forms.DateTimeField(key="value", label="Value"),
            "2026-08-22 14:30",
            datetime(2026, 8, 22, 14, 30, tzinfo=UTC),
        ),
        (
            sl.forms.DateTimeField(key="value", label="Value", timezone=timezone(timedelta(hours=2))),
            "2026-08-22T14:30",
            datetime(2026, 8, 22, 14, 30, tzinfo=timezone(timedelta(hours=2))),
        ),
    ],
)
async def test_temporal_fields_parse_portable_values(field, raw, expected) -> None:
    result = await sl.forms.FormSpec("Temporal", (field,)).evaluate({"value": raw})

    assert result.errors == ()
    assert result.values["value"] == expected


@pytest.mark.parametrize(
    ("field", "raw", "message"),
    [
        (sl.forms.TimeField(key="value", label="Value"), "later", "HH:MM"),
        (sl.forms.TimeField(key="value", label="Value", minimum=time(9)), "08:59", "at or after"),
        (sl.forms.TimeField(key="value", label="Value", maximum=time(17)), "17:01", "at or before"),
        (sl.forms.DateTimeField(key="value", label="Value"), "tomorrow", "YYYY-MM-DD HH:MM"),
        (
            sl.forms.DateTimeField(key="value", label="Value", minimum=datetime(2026, 8, 22, tzinfo=UTC)),
            "2026-08-21 23:59Z",
            "on or after",
        ),
        (
            sl.forms.DateTimeField(key="value", label="Value", maximum=datetime(2026, 8, 22, tzinfo=UTC)),
            "2026-08-22 00:01Z",
            "on or before",
        ),
    ],
)
async def test_temporal_fields_report_parse_and_bound_errors(field, raw, message) -> None:
    result = await sl.forms.FormSpec("Temporal", (field,)).evaluate({"value": raw})

    assert message in sl.text.source_text(result.errors[0].message)


async def test_datetime_field_rejects_ambiguous_local_time_by_default() -> None:
    field = sl.forms.DateTimeField(key="value", label="Value", timezone=ZoneInfo("America/New_York"))

    result = await sl.forms.FormSpec("Temporal", (field,)).evaluate({"value": "2026-11-01 01:30"})

    assert "occurs twice" in sl.text.source_text(result.errors[0].message)


def test_datetime_field_interprets_ordinary_local_time_in_iana_zone() -> None:
    zone = ZoneInfo("America/New_York")

    value = sl.forms.DateTimeField(timezone=zone).parse("2026-08-22 14:30")

    assert value == datetime(2026, 8, 22, 14, 30, tzinfo=zone)


@pytest.mark.parametrize(
    ("policy", "expected"),
    [
        (sl.forms.AmbiguousTimeMode.EARLIER, datetime(2026, 11, 1, 5, 30, tzinfo=UTC)),
        (sl.forms.AmbiguousTimeMode.LATER, datetime(2026, 11, 1, 6, 30, tzinfo=UTC)),
    ],
)
def test_datetime_field_resolves_ambiguous_local_time_by_instant(policy, expected) -> None:
    field = sl.forms.DateTimeField(timezone=ZoneInfo("America/New_York"), ambiguous=policy)

    value = field.parse("2026-11-01 01:30")

    assert value is not None
    assert value.astimezone(UTC) == expected


async def test_datetime_field_rejects_nonexistent_local_time_by_default() -> None:
    field = sl.forms.DateTimeField(key="value", label="Value", timezone=ZoneInfo("America/New_York"))

    result = await sl.forms.FormSpec("Temporal", (field,)).evaluate({"value": "2026-03-08 02:30"})

    assert "does not exist" in sl.text.source_text(result.errors[0].message)


@pytest.mark.parametrize(
    ("zone", "raw", "expected"),
    [
        ("America/New_York", "2026-03-08 02:30", "2026-03-08T03:30:00-04:00"),
        # This zone's half-hour gap catches implementations that always add one hour.
        ("Australia/Lord_Howe", "2026-10-04 02:15", "2026-10-04T02:45:00+11:00"),
    ],
)
def test_datetime_field_shifts_nonexistent_local_time_by_the_gap(zone, raw, expected) -> None:
    field = sl.forms.DateTimeField(
        timezone=ZoneInfo(zone),
        nonexistent=sl.forms.NonexistentTimeMode.SHIFT_FORWARD,
    )

    value = field.parse(raw)

    assert value is not None
    assert value.isoformat() == expected


def test_datetime_field_keeps_explicit_offset_input_exact() -> None:
    field = sl.forms.DateTimeField(timezone=ZoneInfo("America/New_York"))

    value = field.parse("2026-11-01 01:30-05:00")

    assert value is not None
    assert value.isoformat() == "2026-11-01T01:30:00-05:00"
    assert value.astimezone(UTC) == datetime(2026, 11, 1, 6, 30, tzinfo=UTC)


def test_datetime_field_applies_bounds_to_ambiguous_instants() -> None:
    zone = ZoneInfo("America/New_York")
    minimum = datetime(2026, 11, 1, 1, 30, tzinfo=zone, fold=1)
    field = sl.forms.DateTimeField(
        timezone=zone,
        minimum=minimum,
        ambiguous=sl.forms.AmbiguousTimeMode.EARLIER,
    )

    with pytest.raises(sl.forms.FormValueError, match="on or after"):
        field.parse("2026-11-01 01:30")


def test_zoned_datetime_field_returns_instant_and_configured_zone() -> None:
    field = sl.forms.ZonedDateTimeField(timezone="America/New_York")

    value = field.parse("2026-08-22 10:30")

    assert value == sl.temporal.ZonedDateTime(datetime(2026, 8, 22, 14, 30, tzinfo=UTC), "America/New_York")


async def test_zoned_datetime_field_rejects_ambiguous_and_nonexistent_input_by_default() -> None:
    field = sl.forms.ZonedDateTimeField(key="value", label="Value", timezone="America/New_York")
    spec = sl.forms.FormSpec("Zoned", (field,))

    ambiguous = await spec.evaluate({"value": "2026-11-01 01:30"})
    nonexistent = await spec.evaluate({"value": "2026-03-08 02:30"})

    assert "occurs twice" in sl.text.source_text(ambiguous.errors[0].message)
    assert "does not exist" in sl.text.source_text(nonexistent.errors[0].message)


def test_zoned_datetime_field_resolves_local_time_with_policies() -> None:
    overlap = sl.forms.ZonedDateTimeField(
        timezone="America/New_York",
        ambiguous=sl.forms.AmbiguousTimeMode.LATER,
    ).parse("2026-11-01 01:30")
    gap = sl.forms.ZonedDateTimeField(
        timezone="America/New_York",
        nonexistent=sl.forms.NonexistentTimeMode.SHIFT_FORWARD,
    ).parse("2026-03-08 02:30")

    assert overlap is not None
    assert overlap.isoformat() == "2026-11-01 01:30:00-05:00[America/New_York]"
    assert gap is not None
    assert gap.isoformat() == "2026-03-08 03:30:00-04:00[America/New_York]"


def test_zoned_datetime_field_uses_valid_offset_to_select_overlap() -> None:
    field = sl.forms.ZonedDateTimeField(timezone="America/New_York")

    earlier = field.parse("2026-11-01 01:30-04:00")
    later = field.parse("2026-11-01 01:30-05:00")

    assert earlier is not None
    assert earlier.instant == datetime(2026, 11, 1, 5, 30, tzinfo=UTC)
    assert later is not None
    assert later.instant == datetime(2026, 11, 1, 6, 30, tzinfo=UTC)


def test_zoned_datetime_field_rejects_offset_conflicts() -> None:
    field = sl.forms.ZonedDateTimeField(timezone="America/New_York")

    with pytest.raises(sl.forms.FormValueError, match="offset does not match"):
        field.parse("2026-08-22 10:30-05:00")
    with pytest.raises(sl.forms.FormValueError, match="offset does not match"):
        field.parse("2026-03-08 02:30-05:00")


def test_zoned_datetime_field_prefill_round_trips_exact_overlap() -> None:
    field = sl.forms.ZonedDateTimeField(timezone="America/New_York")
    value = sl.temporal.ZonedDateTime(datetime(2026, 11, 1, 6, 30, tzinfo=UTC), "America/New_York")

    prefill = field.format(value)

    assert prefill == "2026-11-01T01:30:00-05:00"
    assert field.parse(prefill) == value


def test_zoned_datetime_field_applies_instant_bounds() -> None:
    field = sl.forms.ZonedDateTimeField(
        timezone="America/New_York",
        minimum=datetime(2026, 11, 1, 6, tzinfo=UTC),
    )

    with pytest.raises(sl.forms.FormValueError, match="on or after"):
        field.parse("2026-11-01 01:30-04:00")


def test_a_prefill_a_control_cannot_be_seeded_with_becomes_no_prefill() -> None:
    """Opaque stored values must not leak into adapters as unsupported prefills."""

    class Opaque:
        pass

    assert sl.forms.DateField().format(Opaque()) is None
    assert sl.forms.TextField().format(Opaque()) is None


def test_a_prefill_that_survived_a_json_round_trip_is_kept() -> None:
    assert sl.forms.DateField().format("2026-08-22") == "2026-08-22"
    assert sl.forms.IntField().format(7) == 7
    assert sl.forms.BoolField().format(value=True) is True


@pytest.mark.parametrize(
    ("stored", "expected"),
    [("false", False), ("0", False), ("OFF", False), ("yes", True), (1, True), ("invalid", None)],
)
def test_boolean_prefill_restores_the_submitted_state(stored: object, expected: bool | None) -> None:
    assert sl.forms.BoolField().format(stored) is expected


@pytest.mark.parametrize(("keys", "checked"), [([], False), (["true"], True), ((), False), (("true",), True)])
def test_checkbox_selection_round_trips_native_values(keys: object, checked: bool) -> None:
    field = sl.forms.BoolField()

    assert field.parse(keys) is checked
    assert field.format_attempted(keys) is checked


async def test_retry_distinguishes_submitted_option_keys_from_typed_prefills() -> None:
    options = (sl.forms.ChoiceOption("a", "Alpha", "b"), sl.forms.ChoiceOption("b", "Beta", "c"))
    single = sl.forms.ChoiceField("One", "one", options=options, default="b")
    many = sl.forms.MultiChoiceField("Many", "many", options=options, default=("b",))
    spec = sl.forms.FormSpec("Choices", (single, many, sl.forms.IntField("Count", "count", default=1)))

    assert spec.prefill_for(single) == "a"
    assert spec.prefill_for(many) == ("a",)
    result = await spec.evaluate({"one": "b", "many": ["b"], "count": "invalid"})
    assert result.errors
    retry = spec.for_retry(result)
    assert retry.prefill_for(single) == "b"
    assert retry.prefill_for(many) == ("b",)
    partial = retry.with_prefill({"one": "b"})
    assert partial.prefill_for(single) == "a"
    assert partial.prefill_for(many) == ("a",)


def test_temporal_field_prefill_uses_isoformat() -> None:
    instant = datetime(2026, 8, 22, 14, 30, tzinfo=UTC)

    assert sl.forms.TimeField().format(time(14, 30)) == "14:30:00"
    assert sl.forms.DateTimeField().format(instant) == "2026-08-22T14:30:00+00:00"


async def test_multi_choice_orders_values_by_declaration_and_accepts_one_key() -> None:
    field = _multi_choice(required=False)

    many = await sl.forms.FormSpec("Many", (field,)).evaluate({"values": ["three", "one"]})
    one = await sl.forms.FormSpec("One", (field,)).evaluate({"values": "two"})

    assert many.values["values"] == (1, 3)
    assert one.values["values"] == (2,)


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
    result = await sl.forms.FormSpec("Many", (field,)).evaluate({"values": raw})

    assert len(result.errors) == 1
    assert message in sl.text.source_text(result.errors[0].message)


def test_multi_choice_prefill_round_trips_typed_values_and_keys() -> None:
    field = _multi_choice(required=False)

    assert field.format((3, 1)) == ("one", "three")
    assert field.format(["two", "one"]) == ("one", "two")


def test_multi_choice_rejects_duplicate_option_keys() -> None:
    with pytest.raises(ValueError, match="option keys must be unique"):
        sl.forms.MultiChoiceField(
            options=(sl.forms.ChoiceOption("same", "One", 1), sl.forms.ChoiceOption("same", "Two", 2))
        )


async def _submitted(event: sl.SubmitEvent) -> None: ...


def test_form_trigger_plans_as_content_with_a_submission_binding() -> None:
    target = _target("html")
    spec = sl.forms.FormSpec("Edit", (sl.forms.TextField(key="name", label="Name"),))

    result = sl.planning.plan(sl.form_trigger("Edit", spec, key="edit", on_submit=_submitted), target=target)

    row = result.scene.expect_body(discord_scene.ComponentsV2).children[0]
    assert isinstance(row, discord_scene.Row)
    assert isinstance(row.items[0], discord_scene.Button)
    assert row.items[0].action == "edit"
    assert result.bindings["edit"].mode is sl.interactions.ActionMode.EXCLUSIVE


@dataclass(frozen=True, slots=True)
class NativeOnlyField(sl.forms.ExtensionField[str]):
    capability: ClassVar[str] = "forms.native-only"

    @override
    def parse(self, raw: object) -> str | None:
        return None if raw is None else str(raw)


def test_extension_field_without_a_fallback_is_a_planning_error() -> None:
    target = _target("html")
    spec = sl.forms.FormSpec("Native", (NativeOnlyField(key="native", label="Native"),))

    with pytest.raises(sl.errors.LayoutInvariantError, match=r"forms\.native-only"):
        sl.planning.plan(sl.form_trigger("Open form", spec, key="native", on_submit=_submitted), target=target)


def test_extension_field_uses_its_portable_fallback() -> None:
    target = _target("html")
    spec = sl.forms.FormSpec(
        "Native",
        (
            NativeOnlyField(
                key="native",
                label="Native",
                fallback=sl.forms.TextField(label="Native id"),
            ),
        ),
    )

    result = sl.planning.plan(sl.form_trigger("Open form", spec, key="native", on_submit=_submitted), target=target)

    assert isinstance(result.scene.expect_body(discord_scene.ComponentsV2).children[0], discord_scene.Row)


@dataclass(frozen=True, slots=True)
class BrokenField(sl.forms.FormField[str]):
    """A field with a bug in its parser, as opposed to input a reader can correct."""

    @override
    def parse(self, raw: object) -> str | None:
        return raw.no_such_attribute  # type: ignore[attr-defined]


async def test_a_bug_in_a_field_propagates_instead_of_becoming_a_field_error() -> None:
    spec = sl.forms.FormSpec("Broken", (BrokenField(key="broken", label="Broken"),))

    with pytest.raises(AttributeError):
        await spec.evaluate({"broken": "value"})


@dataclass(frozen=True, slots=True)
class CorrectableField(sl.forms.FormField[str]):
    @override
    def parse(self, raw: object) -> str | None:
        if raw != "good":
            message = "Type 'good'."
            raise sl.forms.FormValueError(message)
        return "good"


async def test_form_value_error_is_still_reported_to_the_reader() -> None:
    spec = sl.forms.FormSpec("Correctable", (CorrectableField(key="pick", label="Pick"),))

    evaluated = await spec.evaluate({"pick": "bad"})

    assert isinstance(spec.items[0], sl.forms.FormField)
    assert evaluated.errors == (sl.forms.FieldError(spec.items[0], message="Type 'good'."),)


async def test_a_custom_duration_parser_reports_bad_input_as_a_field_error() -> None:
    def parse(value: str) -> int:
        message = "Durations look like 30m."
        raise ValueError(message)

    spec = sl.forms.FormSpec("Duration", (sl.forms.DurationField(key="for", label="For", parser=parse),))

    evaluated = await spec.evaluate({"for": "banana"})

    assert isinstance(spec.items[0], sl.forms.FormField)
    assert evaluated.errors == (sl.forms.FieldError(spec.items[0], message="Durations look like 30m."),)


def test_scale_field_parses_a_picked_point_and_a_typed_one() -> None:
    field = sl.forms.ScaleField(key="score", label="Score")

    assert field.parse("3") == 3
    assert field.parse(5) == 5
    assert [option for option in field.points] == [1, 2, 3, 4, 5]


def test_scale_field_rejects_values_outside_its_span() -> None:
    field = sl.forms.ScaleField(key="score", label="Score", minimum=1, maximum=5)

    with pytest.raises(sl.forms.FormValueError, match="from 1 to 5"):
        field.parse("6")
    with pytest.raises(sl.forms.FormValueError, match="from 1 to 5"):
        field.parse("0")
    with pytest.raises(sl.forms.FormValueError, match="whole number"):
        field.parse("great")


def test_scale_field_labels_named_points_and_numbers_the_rest() -> None:
    field = sl.forms.ScaleField(key="score", labels={1: "Poor", 5: "Excellent"})

    assert field.label_for(1) == "Poor"
    assert field.label_for(3) == "3"
    assert field.label_for(5) == "Excellent"


def test_scale_field_prefill_is_the_option_key() -> None:
    field = sl.forms.ScaleField(key="score")

    assert field.format(4) == "4"
    assert field.format(None) is None


def test_scale_field_needs_a_span_to_pick_from() -> None:
    with pytest.raises(ValueError, match="maximum greater than minimum"):
        sl.forms.ScaleField(key="score", minimum=3, maximum=3)


async def test_shared_field_error_resolves_inherited_declarations_and_deduplicates() -> None:
    class Thresholds(sl.forms.Form):
        post = sl.forms.FloatField()
        remove = sl.forms.FloatField()

        @override
        def validate(self) -> tuple[sl.forms.FormIssue, ...]:
            return (sl.forms.FieldError(Thresholds.post, Thresholds.remove, Thresholds.post, message="Bad order"),)

    class Inherited(Thresholds):
        pass

    spec = Inherited().spec().with_prefill({"post": 1})
    result = await spec.evaluate({"post": "1", "remove": "2"})
    (error,) = result.errors
    assert isinstance(error, sl.forms.FieldError)
    assert error.fields == spec.items
    assert error.message == sl.plain("Bad order")


async def test_field_error_rejects_a_foreign_field_even_with_the_same_key() -> None:
    own = sl.forms.TextField(key="name", label="Name")
    foreign = sl.forms.TextField(key="name", label="Name")
    spec = sl.forms.FormSpec(
        "Names", (own,), validator=lambda values: (sl.forms.FieldError(foreign, message="Wrong field"),)
    )
    with pytest.raises(ValueError, match="outside this form"):
        await spec.evaluate({"name": "Ada"})


def test_field_error_requires_field_objects() -> None:
    with pytest.raises(TypeError, match="one or more"):
        sl.forms.FieldError(message="No field")
    with pytest.raises(TypeError, match="one or more"):
        sl.forms.FieldError("name", message="Not a field")  # type: ignore


def test_prefill_does_not_claim_to_be_a_parsed_value() -> None:
    form = ProfileForm(name="Ada", age="not an age")
    assert form.prefill["age"] == "not an age"
    with pytest.raises(sl.forms.FieldNotReadyError, match="age"):
        _ = form.age


async def test_optional_blank_and_zero_are_distinct_parsed_values() -> None:
    class Values(sl.forms.Form):
        number = sl.forms.IntField(required=False)
        flag = sl.forms.BoolField()

    form = Values()
    with pytest.raises(sl.forms.FieldNotReadyError):
        _ = form.number
    await form.spec().evaluate({"number": "", "flag": False})
    assert form.number is None
    assert form.flag is False
    await form.spec().evaluate({"number": "0", "flag": False})
    assert form.number == 0


async def test_from_submission_binds_values_without_treating_them_as_prefill() -> None:
    from squid_ui.testing import submit_event

    form = ProfileForm.from_submission(submit_event({"name": "Ada", "age": 36, "public": False}))
    assert form.name == "Ada"
    assert form.age == 36
    assert form.public is False
    assert form.prefill == {"public": False}

    event = submit_event({"name": "Ada"})
    from dataclasses import replace

    with pytest.raises(ValueError, match="invalid submission"):
        ProfileForm.from_submission(replace(event, errors=(sl.forms.FormError("Rejected"),)))
