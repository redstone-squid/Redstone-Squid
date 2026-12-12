"""Discord form presentation, submission funnel, and validation retry."""

import asyncio
from typing import Literal, cast, override
from unittest.mock import AsyncMock, Mock

import anyio
import discord
import pytest

import squid_ui as sl
from squid_ui.content.entity import EntityKind, EntityRef, EntityType
from squid_ui.ext.discord import Everyone, MessageRoot
from squid_ui.ext.discord.access import Allowed, Check
from squid_ui.ext.discord.modal import (
    CheckboxGroupField,
    EntityField,
    FileField,
    _entity_defaults,
    build_form_modal,
)
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import commit_render, interaction_harness, query
from squid_ui.interactions.forms import FormText
from squid_ui.selectors import select as select_node


async def _ignore_raw(interaction, values) -> None: ...


def _component(modal: discord.ui.Modal) -> discord.ui.Item:
    label = modal.children[0]
    assert isinstance(label, discord.ui.Label)
    return label.component


def test_form_items_preserve_static_text_order() -> None:
    spec = sl.forms.FormSpec(
        "Ordered",
        (FormText("Before"), sl.forms.TextField(key="name", label="Name"), FormText("After")),
    )

    modal = build_form_modal(spec, on_submit=_ignore_raw)

    assert isinstance(modal.children[0], discord.ui.TextDisplay)
    assert isinstance(modal.children[1], discord.ui.Label)
    assert isinstance(modal.children[2], discord.ui.TextDisplay)


def test_checkbox_group_uses_native_component_and_typed_declaration_order() -> None:
    fallback = sl.forms.MultiChoiceField(
        options=(sl.forms.ChoiceOption("a", "A", 1), sl.forms.ChoiceOption("b", "B", 2)),
        required=False,
    )
    field = CheckboxGroupField(
        key="checks",
        label="Checks",
        options=fallback.options,
        required=False,
        fallback=fallback,
    )

    modal = build_form_modal(sl.forms.FormSpec("Checks", (field,)), on_submit=_ignore_raw)

    assert isinstance(_component(modal), discord.ui.CheckboxGroup)
    assert field.parse(["b", "a"]) == (1, 2)
    assert field.parse([]) == ()


@pytest.mark.parametrize(
    ("field", "component_type"),
    [
        (sl.forms.TextField(key="value", label="Value"), discord.ui.TextInput),
        (sl.forms.TextAreaField(key="value", label="Value"), discord.ui.TextInput),
        (sl.forms.IntField(key="value", label="Value"), discord.ui.TextInput),
        (sl.forms.FloatField(key="value", label="Value"), discord.ui.TextInput),
        (sl.forms.DurationField(key="value", label="Value"), discord.ui.TextInput),
        (sl.forms.DateField(key="value", label="Value"), discord.ui.TextInput),
        (sl.forms.TimeField(key="value", label="Value"), discord.ui.TextInput),
        (sl.forms.DateTimeField(key="value", label="Value"), discord.ui.TextInput),
        (sl.forms.ZonedDateTimeField(key="value", label="Value"), discord.ui.TextInput),
        (
            sl.forms.ChoiceField(
                key="value",
                label="Value",
                options=(sl.forms.ChoiceOption("a", "A", "a"), sl.forms.ChoiceOption("b", "B", "b")),
            ),
            discord.ui.RadioGroup,
        ),
        (
            sl.forms.MultiChoiceField(
                key="value",
                label="Value",
                options=(sl.forms.ChoiceOption("a", "A", "a"), sl.forms.ChoiceOption("b", "B", "b")),
            ),
            discord.ui.Select,
        ),
        (sl.forms.BoolField(key="value", label="Value"), discord.ui.Checkbox),
        (EntityField(key="value", label="Value", entity_type=EntityType.ROLE), discord.ui.RoleSelect),
        (FileField(key="value", label="Value"), discord.ui.FileUpload),
    ],
)
def test_portable_and_discord_fields_build_native_modal_components(field, component_type) -> None:
    modal = build_form_modal(sl.forms.FormSpec("Fields", (field,)), on_submit=_ignore_raw)

    assert isinstance(_component(modal), component_type)


def test_zoned_datetime_field_exposes_configured_timezone_as_description_fallback() -> None:
    field = sl.forms.ZonedDateTimeField(key="value", label="Value", timezone="America/New_York")

    modal = build_form_modal(sl.forms.FormSpec("Zoned", (field,)), on_submit=_ignore_raw)

    label = modal.children[0]
    assert isinstance(label, discord.ui.Label)
    assert label.description == "America/New_York"


@pytest.mark.parametrize(
    ("component", "wire_type"),
    [
        (discord.ui.Select(options=[discord.SelectOption(label="One", value="one")]), 3),
        (discord.ui.UserSelect(), 5),
        (discord.ui.RoleSelect(), 6),
        (discord.ui.MentionableSelect(), 7),
        (discord.ui.ChannelSelect(), 8),
        (discord.ui.FileUpload(), 19),
        (
            discord.ui.RadioGroup(
                options=[
                    discord.RadioGroupOption(label="One", value="one"),
                    discord.RadioGroupOption(label="Two", value="two"),
                ]
            ),
            21,
        ),
        (
            discord.ui.CheckboxGroup(
                options=[
                    discord.CheckboxGroupOption(label="One", value="one"),
                    discord.CheckboxGroupOption(label="Two", value="two"),
                ]
            ),
            22,
        ),
    ],
)
def test_discordpy_modal_component_inventory_serializes_through_labels(
    component: discord.ui.Item,
    wire_type: int,
) -> None:
    modal = discord.ui.Modal(title="Inventory")
    modal.add_item(discord.ui.Label(text="Field", component=component))

    label = modal.to_dict()["components"][0]

    assert label["type"] == 18
    assert label["component"]["type"] == wire_type


def test_modal_budget_rejects_implicit_chunking() -> None:
    spec = sl.forms.FormSpec(
        "Too large",
        tuple(sl.forms.TextField(key=f"field-{index}", label=f"Field {index}") for index in range(6)),
    )

    with pytest.raises(sl.errors.LayoutInvariantError, match="1-5"):
        build_form_modal(spec, on_submit=_ignore_raw)


@pytest.mark.parametrize("count", [1, 2, 10, 11, 25])
@pytest.mark.parametrize("required", [False, True])
async def test_choice_option_counts_preserve_defaults_and_submission[RequiredT: (Literal[True], Literal[False])](
    count: int, required: RequiredT
) -> None:
    submitted: dict[str, object] = {}

    async def capture(_interaction: discord.Interaction, values: dict[str, object]) -> None:
        submitted.update(values)

    field = sl.forms.ChoiceField(
        key="setting",
        label="Setting",
        required=required,
        options=tuple(sl.forms.ChoiceOption(f"choice-{index}", f"Choice {index}", index) for index in range(count)),
    )
    modal = build_form_modal(sl.forms.FormSpec("Settings", (field,), prefill={"setting": count - 1}), on_submit=capture)
    component = _component(modal)
    selected = f"choice-{count - 1}"
    if 2 <= count <= 10:
        assert isinstance(component, discord.ui.RadioGroup)
        component._value = selected
    else:
        assert isinstance(component, discord.ui.Select)
        assert component.min_values == int(required)
        assert component.max_values == 1
        component._values = [selected]
    assert component.required is required
    assert [option.value for option in component.options if option.default] == [selected]

    await modal.on_submit(interaction_harness())

    assert submitted == {"setting": selected}
    assert field.parse(submitted["setting"]) == count - 1
    if not required:
        if isinstance(component, discord.ui.Select):
            component._values = []
        else:
            component._value = None
        await modal.on_submit(interaction_harness())
        assert submitted == {"setting": None}
        assert field.parse(submitted["setting"]) is None


@pytest.mark.parametrize("count", [0, 26])
def test_choice_rejects_unsupported_option_counts(count: int) -> None:
    field = sl.forms.ChoiceField(
        key="setting",
        label="Setting",
        options=tuple(sl.forms.ChoiceOption(str(index), f"Choice {index}", index) for index in range(count)),
    )

    with pytest.raises(sl.errors.LayoutInvariantError, match="1-25"):
        build_form_modal(sl.forms.FormSpec("Settings", (field,)), on_submit=_ignore_raw)


def test_multi_choice_builds_select_cardinality_and_defaults() -> None:
    field = sl.forms.MultiChoiceField(
        key="values",
        label="Values",
        required=False,
        options=tuple(sl.forms.ChoiceOption(str(index), f"Choice {index}", index) for index in range(4)),
        minimum=1,
        maximum=3,
    )
    modal = build_form_modal(sl.forms.FormSpec("Many", (field,), prefill={"values": (1, "3")}), on_submit=_ignore_raw)

    component = _component(modal)
    assert isinstance(component, discord.ui.Select)
    assert component.min_values == 1
    assert component.max_values == 3
    assert [option.value for option in component.options if option.default] == ["1", "3"]


def test_required_selection_controls_emit_positive_minima() -> None:
    options = (sl.forms.ChoiceOption("a", "Alpha", 1),)
    spec = sl.forms.FormSpec(
        "Required",
        (
            sl.forms.MultiChoiceField("Menu", "menu", options=options),
            CheckboxGroupField("Group", "group", options=options),
            EntityField("User", "user", minimum=0),
            FileField("File", "file", minimum=0),
        ),
    )
    modal = build_form_modal(spec, on_submit=_ignore_raw)
    for label in modal.to_dict()["components"]:
        assert label["component"]["required"]
        assert label["component"]["min_values"] == 1


def test_multi_choice_rejects_more_than_twenty_five_options() -> None:
    field = sl.forms.MultiChoiceField(
        key="values",
        label="Values",
        options=tuple(sl.forms.ChoiceOption(str(index), f"Choice {index}", index) for index in range(26)),
    )

    with pytest.raises(sl.errors.LayoutInvariantError, match="1-25"):
        build_form_modal(sl.forms.FormSpec("Many", (field,)), on_submit=_ignore_raw)


async def test_file_reader_wraps_discord_attachments_in_portable_values() -> None:
    submitted: dict[str, object] = {}

    async def capture(_interaction, values: dict[str, object]) -> None:
        submitted.update(values)

    modal = build_form_modal(sl.forms.FormSpec("Upload", (FileField(key="file", label="File"),)), on_submit=capture)
    component = _component(modal)
    assert isinstance(component, discord.ui.FileUpload)
    attachment = Mock(spec=discord.Attachment)
    attachment.filename = "build.litematic"
    attachment.content_type = "application/octet-stream"
    attachment.size = 42
    attachment.url = "https://cdn.example.invalid/build.litematic"
    attachment.read = AsyncMock(return_value=b"schematic")
    component._values = [attachment]  # pyrefly: ignore[missing-attribute]

    await modal.on_submit(interaction_harness())

    uploaded = cast(tuple[sl.forms.UploadedFile, ...], submitted["file"])[0]
    assert (uploaded.name, uploaded.media_type, uploaded.size, uploaded.url) == (
        "build.litematic",
        "application/octet-stream",
        42,
        "https://cdn.example.invalid/build.litematic",
    )
    assert await uploaded.read() == b"schematic"


def test_file_field_rejects_more_than_ten_uploads() -> None:
    with pytest.raises(sl.errors.LayoutInvariantError, match="0-10"):
        build_form_modal(
            sl.forms.FormSpec("Upload", (FileField(key="file", label="File", maximum=11),)),
            on_submit=_ignore_raw,
        )


class DurationPanel(sl.Component[ComponentsV2Target]):
    seconds: int = sl.state(0)

    def __init__(self, *, validation: sl.forms.FormValidationMode = sl.forms.FormValidationMode.RETRY) -> None:
        self.events: list[sl.SubmitEvent] = []
        self.spec = sl.forms.FormSpec(
            "Duration",
            (sl.forms.DurationField(key="duration", label="Duration"),),
            validation=validation,
        )

    @override
    def render(self) -> sl.LayoutNode:
        return sl.form_trigger("Duration", self.spec, key="duration", on_submit=self.submitted)

    async def submitted(self, event: sl.SubmitEvent) -> None:
        self.events.append(event)
        if not event.errors:
            self.seconds = cast(int, event.values["duration"])


def _text_input(modal: discord.ui.Modal) -> discord.ui.TextInput:
    component = _component(modal)
    assert isinstance(component, discord.ui.TextInput)
    return component


async def _open_form(panel: DurationPanel, message_root: MessageRoot) -> discord.ui.Modal:
    interaction = interaction_harness()
    await message_root.dispatch("duration", interaction)
    modal = interaction.response.send_modal.await_args.args[0]
    assert isinstance(modal, discord.ui.Modal)
    return modal


async def test_form_trigger_reserves_the_initial_response_during_access() -> None:
    async def allow(_: discord.Interaction) -> Allowed:
        await anyio.sleep(0.03)
        return Allowed()

    panel = DurationPanel()
    root = MessageRoot(panel, access=Check(allow), timeout=None, acknowledgement_timeout=0.01)
    commit_render(root)
    interaction = interaction_harness()
    await root.dispatch("duration", interaction)
    interaction.response.defer.assert_not_awaited()
    interaction.response.send_modal.assert_awaited_once()


async def test_invalid_submission_preserves_input_for_framework_retry() -> None:
    panel = DurationPanel()
    message_root = MessageRoot(panel, access=Everyone(), timeout=None)
    commit_render(message_root)
    modal = await _open_form(panel, message_root)
    _text_input(modal)._value = "eventually"  # pyrefly: ignore[missing-attribute]

    submission = interaction_harness()
    await modal.on_submit(submission)

    assert panel.events == []
    retry_view = submission.response.send_message.await_args.kwargs["view"]
    texts = [item.content for item in retry_view.walk_children() if isinstance(item, discord.ui.TextDisplay)]
    assert any("Duration" in text and "30m" in text for text in texts)
    retry = query(retry_view, select_node(discord.ui.Button)).all()[0].node

    retry_interaction = interaction_harness()
    await retry.callback(retry_interaction)
    retried = retry_interaction.response.send_modal.await_args.args[0]
    assert _text_input(retried).default == "eventually"


async def test_shared_error_displays_both_labels_and_message_once() -> None:
    start = sl.forms.TextField(key="start", label="Start")
    end = sl.forms.TextField(key="end", label="End")
    panel = DurationPanel()
    panel.spec = sl.forms.FormSpec(
        "Range",
        (start, end),
        validator=lambda values: (sl.forms.FieldError(start, end, message="Invalid range"),),
    )
    message_root = MessageRoot(panel, access=Everyone(), timeout=None)
    commit_render(message_root)
    modal = await _open_form(panel, message_root)
    for item in modal.walk_children():
        if isinstance(item, discord.ui.TextInput):
            item._value = "value"  # pyrefly: ignore[missing-attribute]

    submission = interaction_harness()
    await modal.on_submit(submission)

    retry_view = submission.response.send_message.await_args.kwargs["view"]
    text = "\n".join(item.content for item in retry_view.walk_children() if isinstance(item, discord.ui.TextDisplay))
    assert text.count("Invalid range") == 1
    assert "Start, End" in text
    retry = query(retry_view, select_node(discord.ui.Button)).all()[0].node
    assert retry.label == "Try again"


async def test_valid_submission_dispatches_typed_event_and_commits_the_runtime() -> None:
    """A submission commits even when it changes nothing the reader can see.

    This panel renders the same trigger whatever `seconds` holds, so the render that follows
    the submission is suppressed as redundant and the live Discord generation is deliberately
    retained. What must still happen is the application commit -- the event dispatched, the
    state written, the bindings published -- which is exactly the boundary `on_committed`
    reports and `on_presented` does not.
    """
    panel = DurationPanel()
    message_root = MessageRoot(panel, access=Everyone(), timeout=None)
    committed: list[MessageRoot] = []
    presented: list[MessageRoot] = []
    commit_render(message_root)
    message_root.on_committed(committed.append)
    message_root.on_presented(presented.append)
    generation = message_root.generation
    modal = await _open_form(panel, message_root)
    _text_input(modal)._value = "2h"  # pyrefly: ignore[missing-attribute]

    await modal.on_submit(interaction_harness())

    assert panel.seconds == 7200
    assert len(panel.events) == 1
    assert isinstance(panel.events[0], sl.SubmitEvent)
    assert panel.events[0].values == {"duration": 7200}
    assert committed == [message_root], "the submission committed the application runtime"
    assert presented == [], "nothing visible moved, so no presentation was published"
    assert message_root.generation == generation, "a suppressed render retains the live generation"


async def test_exclusive_submission_from_a_stale_generation_is_ignored() -> None:
    panel = DurationPanel()
    message_root = MessageRoot(panel, access=Everyone(), timeout=None)
    commit_render(message_root)
    modal = await _open_form(panel, message_root)
    _text_input(modal)._value = "2h"  # pyrefly: ignore[missing-attribute]
    panel.seconds = 60
    commit_render(message_root)

    submission = interaction_harness()
    await modal.on_submit(submission)

    assert panel.seconds == 60
    assert panel.events == []
    submission.response.defer.assert_awaited_once()


async def test_accept_and_mark_delivers_parse_errors_to_the_handler() -> None:
    panel = DurationPanel(validation=sl.forms.FormValidationMode.ACCEPT_AND_MARK)
    message_root = MessageRoot(panel, access=Everyone(), timeout=None)
    commit_render(message_root)
    modal = await _open_form(panel, message_root)
    _text_input(modal)._value = "bad"  # pyrefly: ignore[missing-attribute]

    await modal.on_submit(interaction_harness())

    assert len(panel.events) == 1
    (error,) = panel.events[0].errors
    assert isinstance(error, sl.forms.FieldError)
    assert tuple(field.key for field in error.fields) == ("duration",)
    assert sl.text.source_text(error.message) == "Enter a duration such as 30m, 12h, or 7d."


def test_scale_field_renders_a_radio_group_within_the_radio_span() -> None:
    field = sl.forms.ScaleField(key="score", label="Score", labels={1: "Poor", 5: "Excellent"})
    modal = build_form_modal(sl.forms.FormSpec("Rate", (field,), prefill={"score": 4}), on_submit=_ignore_raw)

    component = _component(modal)
    assert isinstance(component, discord.ui.RadioGroup)
    assert [option.value for option in component.options] == ["1", "2", "3", "4", "5"]
    assert [option.label for option in component.options] == ["Poor", "2", "3", "4", "Excellent"]
    assert [option.value for option in component.options if option.default] == ["4"]


def test_a_wide_scale_falls_back_to_a_parsed_text_input() -> None:
    field = sl.forms.ScaleField(key="score", label="Score", minimum=0, maximum=100)
    modal = build_form_modal(sl.forms.FormSpec("Rate", (field,), prefill={"score": 42}), on_submit=_ignore_raw)

    component = _component(modal)
    assert isinstance(component, discord.ui.TextInput)
    assert component.default == "42"
    assert component.placeholder == "0\N{EN DASH}100"
    assert field.parse("42") == 42


@pytest.mark.parametrize(
    ("prefill", "expected"),
    [
        (None, []),
        (7, [(7, discord.SelectDefaultValueType.role)]),
        ([7, 8], [(7, discord.SelectDefaultValueType.role), (8, discord.SelectDefaultValueType.role)]),
        (EntityRef(kind=EntityKind.USER, id=9), [(9, discord.SelectDefaultValueType.user)]),
        (
            discord.SelectDefaultValue(id=11, type=discord.SelectDefaultValueType.channel),
            [(11, discord.SelectDefaultValueType.channel)],
        ),
    ],
)
def test_entity_prefills_resolve_to_explicitly_typed_default_values(prefill, expected) -> None:
    """A bare `discord.Object` would make discord.py guess the kind, and reject it outright on a
    mentionable select, so every prefill shape has to carry its type across explicitly."""
    defaults = _entity_defaults(prefill, EntityType.ROLE)

    assert [(value.id, value.type) for value in defaults] == expected


def test_entity_prefill_of_unknown_kind_is_dropped_rather_than_guessed() -> None:
    defaults = _entity_defaults(["not an entity", object()], EntityType.ROLE)

    assert defaults == []


def test_mentionable_entity_prefill_drops_bare_ids_it_cannot_type() -> None:
    """A mentionable select accepts both users and roles, so an id alone does not say which."""
    defaults = _entity_defaults([5, EntityRef(kind=EntityKind.ROLE, id=6)], EntityType.MENTIONABLE)

    assert [(value.id, value.type) for value in defaults] == [(6, discord.SelectDefaultValueType.role)]


@pytest.mark.parametrize("custom_invalid", [False, True])
async def test_descriptor_form_hooks_keep_invalid_attempts_out_of_on_submit(custom_invalid: bool) -> None:
    submitted: list[tuple[int, str | None]] = []
    invalid: list[sl.InvalidSubmitEvent] = []

    class DurationForm(sl.forms.Form):
        duration = sl.forms.IntField()
        note = sl.forms.TextField(required=False)

        @override
        async def on_submit(self, event: sl.SubmitEvent) -> None:
            submitted.append((self.duration, self.note))

    class CustomForm(DurationForm):
        @override
        async def on_invalid(self, event: sl.InvalidSubmitEvent) -> None:
            invalid.append(event)
            with pytest.raises(sl.forms.FieldNotReadyError):
                _ = self.duration
            assert self.note is None
            await event.retry()

    form = CustomForm(duration="initial") if custom_invalid else DurationForm(duration="initial")

    class Panel(sl.Component[ComponentsV2Target]):
        @override
        def render(self) -> sl.LayoutNode:
            return sl.form_trigger("Duration", form, key="duration")

    root = MessageRoot(Panel(), access=Everyone(), timeout=None)
    commit_render(root)
    opening = interaction_harness()
    await root.dispatch("duration", opening)
    modal = opening.response.send_modal.await_args.args[0]
    inputs = [item for item in modal.walk_children() if isinstance(item, discord.ui.TextInput)]
    inputs[0]._value = "bad"  # pyrefly: ignore[missing-attribute]
    inputs[1]._value = ""  # pyrefly: ignore[missing-attribute]
    attempt = interaction_harness()
    await modal.on_submit(attempt)
    assert submitted == []
    if custom_invalid:
        assert len(invalid) == 1
        assert invalid[0].attempted == {"duration": "bad", "note": ""}
        assert invalid[0].values == {"note": None}
    view = attempt.response.send_message.await_args.kwargs["view"]
    retry = query(view, select_node(discord.ui.Button)).all()[0].node
    opening = interaction_harness()
    await retry.callback(opening)
    modal = opening.response.send_modal.await_args.args[0]
    inputs = [item for item in modal.walk_children() if isinstance(item, discord.ui.TextInput)]
    assert inputs[0].default == "bad"
    inputs[0]._value = "42"  # pyrefly: ignore[missing-attribute]
    inputs[1]._value = ""  # pyrefly: ignore[missing-attribute]
    await modal.on_submit(interaction_harness())
    assert submitted == [(42, None)]


@pytest.mark.parametrize("cancel", [False, True])
async def test_slow_submission_is_acknowledged_and_settles_with_its_handler(cancel: bool) -> None:
    started, release, acknowledged = asyncio.Event(), asyncio.Event(), asyncio.Event()

    class SlowDuration(DurationPanel):
        @override
        async def submitted(self, event: sl.SubmitEvent) -> None:
            self.seconds = 120
            started.set()
            await release.wait()

    panel = SlowDuration()
    root = MessageRoot(panel, access=Everyone(), timeout=None, acknowledgement_timeout=0.01)
    commit_render(root)
    modal = await _open_form(panel, root)
    _text_input(modal)._value = "2m"  # pyrefly: ignore[missing-attribute]
    interaction = interaction_harness()

    async def defer(**kwargs: object) -> None:
        interaction.response._done = True
        acknowledged.set()

    interaction.response.defer.side_effect = defer
    with anyio.fail_after(2):
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(modal.on_submit, interaction)
            await started.wait()
            await acknowledged.wait()
            interaction.response.defer.assert_awaited_once()
            if cancel:
                tasks.cancel_scope.cancel()
            else:
                release.set()

    assert panel.seconds == (0 if cancel else 120)
