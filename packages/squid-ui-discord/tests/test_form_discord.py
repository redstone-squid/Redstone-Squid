"""Discord form presentation, submission funnel, and validation retry."""

import asyncio
from dataclasses import KW_ONLY
from typing import cast, override
from unittest.mock import AsyncMock, Mock

import anyio
import discord
import pytest

import squid_ui as ui
from squid_ui.ext.discord import Everyone, MessageRoot
from squid_ui.ext.discord.modal import (
    FileField,
    build_form_modal,
)
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import commit_render, interaction_harness, press_label, query
from squid_ui.interactions.forms import FormText
from squid_ui.selectors import select as select_node


async def _ignore_raw(interaction, values) -> None: ...


def _component(modal: discord.ui.Modal) -> discord.ui.Item:
    label = modal.children[0]
    assert isinstance(label, discord.ui.Label)
    return label.component


def test_form_items_preserve_static_text_order() -> None:
    spec = ui.forms.FormSpec(
        "Ordered",
        (FormText("Before"), ui.forms.TextField(key="name", label="Name"), FormText("After")),
    )

    modal = build_form_modal(spec, on_submit=_ignore_raw)

    assert isinstance(modal.children[0], discord.ui.TextDisplay)
    assert isinstance(modal.children[1], discord.ui.Label)
    assert isinstance(modal.children[2], discord.ui.TextDisplay)


def test_modal_budget_rejects_implicit_chunking() -> None:
    spec = ui.forms.FormSpec(
        "Too large",
        tuple(ui.forms.TextField(key=f"field-{index}", label=f"Field {index}") for index in range(6)),
    )

    with pytest.raises(ui.errors.LayoutInvariantError, match="1-5"):
        build_form_modal(spec, on_submit=_ignore_raw)


def test_multi_choice_builds_select_cardinality_and_defaults() -> None:
    field = ui.forms.MultiChoiceField(
        key="values",
        label="Values",
        required=False,
        options=tuple(ui.forms.ChoiceOption(str(index), f"Choice {index}", index) for index in range(4)),
        minimum=1,
        maximum=3,
    )
    modal = build_form_modal(ui.forms.FormSpec("Many", (field,), prefill={"values": (1, "3")}), on_submit=_ignore_raw)

    component = _component(modal)
    assert isinstance(component, discord.ui.Select)
    assert component.min_values == 1
    assert component.max_values == 3
    assert [option.value for option in component.options if option.default] == ["1", "3"]


async def test_file_reader_wraps_discord_attachments_in_portable_values() -> None:
    submitted: dict[str, object] = {}

    async def capture(_interaction, values: dict[str, object]) -> None:
        submitted.update(values)

    modal = build_form_modal(ui.forms.FormSpec("Upload", (FileField(key="file", label="File"),)), on_submit=capture)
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

    uploaded = cast(tuple[ui.forms.UploadedFile, ...], submitted["file"])[0]
    assert (uploaded.name, uploaded.media_type, uploaded.size, uploaded.url) == (
        "build.litematic",
        "application/octet-stream",
        42,
        "https://cdn.example.invalid/build.litematic",
    )
    assert await uploaded.read() == b"schematic"


class DurationPanel(ui.Component[ComponentsV2Target]):
    _: KW_ONLY
    validation: ui.forms.FormValidationMode = ui.forms.FormValidationMode.RETRY
    seconds: int = ui.state(0)
    edits = ui.history()

    @override
    def setup(self) -> None:
        self.events: list[ui.SubmitEvent] = []
        self.spec = ui.forms.FormSpec(
            "Duration",
            (ui.forms.DurationField(key="duration", label="Duration"),),
            validation=self.validation,
        )

    @override
    def render(self) -> ui.LayoutNode:
        submit = ui.command(self.submitted, record=ui.Recording(self.edits, "Set duration"))
        return ui.form_trigger("Duration", self.spec, key="duration", on_submit=submit)

    async def submitted(self, event: ui.SubmitEvent) -> None:
        self.events.append(event)
        if not event.errors:
            self.seconds = cast(int, event.values["duration"])


def _text_input(modal: discord.ui.Modal) -> discord.ui.TextInput:
    component = _component(modal)
    assert isinstance(component, discord.ui.TextInput)
    return component


async def _open_form(panel: DurationPanel, message_root: MessageRoot) -> discord.ui.Modal:
    interaction = interaction_harness()
    await press_label(message_root, "Duration", interaction)
    modal = interaction.response.send_modal.await_args.args[0]
    assert isinstance(modal, discord.ui.Modal)
    return modal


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

    assert panel.edits.undo_label == "Set duration"
    assert panel.seconds == 7200
    assert len(panel.events) == 1
    assert isinstance(panel.events[0], ui.SubmitEvent)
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


@pytest.mark.parametrize("cancel", [False, True])
async def test_slow_submission_is_acknowledged_and_settles_with_its_handler(cancel: bool) -> None:
    started, release, acknowledged = asyncio.Event(), asyncio.Event(), asyncio.Event()

    class SlowDuration(DurationPanel):
        @override
        async def submitted(self, event: ui.SubmitEvent) -> None:
            self.seconds = 120
            started.set()
            await release.wait()

    panel = SlowDuration()
    root = MessageRoot(panel, access=Everyone(), timeout=None, discord_latency=2.99)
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
