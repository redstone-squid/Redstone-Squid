"""The build workbench demonstrates actual framework behavior across message roots."""

from dataclasses import replace

import anyio
import discord
import pytest

import squid_ui.ext.discord as sd
from squid.bot.showcase.workbench import BuildForm, BuildInput, BuildPreview, BuildSample, Workbench
from squid_i18n import source_text
from squid_reactivity import transaction
from squid_reactivity.topics import LocalTopicBus
from squid_replication import LoroBackend, Replica
from squid_ui.ext.discord import MessageRoot, Owner
from squid_ui.ext.discord.messages.scheduler import MessageRootScheduler
from squid_ui.ext.discord.testing import (
    assert_within_limits,
    commit_render,
    delivered_to,
    interaction_harness,
    message_harness,
)
from squid_ui.selectors import select


def workbench() -> tuple[BuildInput, Workbench, MessageRoot, MessageRoot, MessageRootScheduler]:
    bus = LocalTopicBus()
    scheduler = MessageRootScheduler(bus)
    draft = BuildInput()
    editor = Workbench(draft)
    return (
        draft,
        editor,
        MessageRoot(editor, access=Owner(7), scheduler=scheduler, timeout=None),
        MessageRoot(BuildPreview(draft), access=Owner(7), scheduler=scheduler, timeout=None),
        scheduler,
    )


async def test_presets_update_other_message_and_undo() -> None:
    draft, _, writer, reader, scheduler = workbench()
    await writer.send(delivered_to(message_harness(message_id=1)))
    await reader.send(delivered_to(message_harness(message_id=2)))
    await writer.dispatch("large", interaction_harness(user_id=7))
    assert draft.build.oversized
    assert reader in scheduler._queued
    assert_within_limits(commit_render(reader))
    assert reader.plan is not None
    assert reader.plan.report.events
    await writer.dispatch("undo", interaction_harness(user_id=7))
    assert draft.build == BuildSample()
    await writer.dispatch("redo", interaction_harness(user_id=7))
    assert draft.build.oversized


@pytest.mark.parametrize("oversized", [False, True])
def test_preview_and_editor_fit(oversized: bool) -> None:
    draft, _, writer, reader, _ = workbench()
    draft.build = replace(draft.build, oversized=oversized)
    assert_within_limits(commit_render(writer))
    assert_within_limits(commit_render(reader))


def test_form_validates_dimensions_without_losing_values() -> None:
    draft = BuildInput()
    editor = Workbench(draft)
    form = BuildForm(draft, editor.history)
    form.dimensions = "0x4x3"
    assert tuple(form.validate())
    assert form.prefill["name"] == draft.build.title
    form.dimensions = "4 x 4 x 3"
    assert not tuple(form.validate())


async def test_publish_captures_revision_and_rejects_duplicate_start() -> None:
    draft, _, writer, reader, _ = workbench()
    await writer.send(delivered_to(message_harness(message_id=1)))
    await reader.send(delivered_to(message_harness(message_id=2)))
    generation = writer.generation
    execution = None
    async with anyio.create_task_group() as tasks:
        tasks.start_soon(writer.dispatch, "publish", interaction_harness(user_id=7))
        with anyio.fail_after(3):
            while draft.publication is None:
                await anyio.sleep(0.01)
        execution = draft.publication
        assert draft.publishing
        tasks.start_soon(reader.dispatch, "tag-2", interaction_harness(user_id=7))
        with anyio.fail_after(3):
            while "Seamless" not in draft.tags.value:
                await anyio.sleep(0.01)
        assert draft.publishing
        await writer.dispatch("publish", interaction_harness(user_id=7), generation=generation)
        assert draft.publication is execution
        await writer.dispatch("large", interaction_harness(user_id=7))
    assert execution is not None
    assert await execution == (BuildSample(), frozenset({"Flush"}))
    assert draft.publication_text() == "Draft changed · publish again"


async def test_failed_publication_can_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    async def skip_demo_delay(delay: float) -> None:
        await anyio.sleep(0)

    monkeypatch.setattr("squid.bot.showcase.workbench.sleep", skip_demo_delay)
    draft, editor, writer, _, _ = workbench()
    await writer.send(delivered_to(message_harness()))
    await writer.dispatch("fail", interaction_harness(user_id=7))
    await writer.dispatch("publish", interaction_harness(user_id=7))
    execution = draft.publication
    assert execution is not None
    with pytest.raises(RuntimeError, match="Simulated connection failure"):
        await execution
    assert not editor.fail_next
    assert not draft.publishing
    assert "retry" in draft.publication_text()
    await writer.dispatch("publish", interaction_harness(user_id=7))
    retry = draft.publication
    assert retry is not None
    assert retry is not execution
    await retry
    assert draft.publication_text() == "Published · simulated"


async def test_inspector_captures_committed_report_and_refreshes() -> None:
    draft = BuildInput()
    editor = Workbench(draft)
    draft.build = replace(draft.build, oversized=True)
    preview = BuildPreview(draft)
    async with sd.testing.stage(preview) as ui:
        assert ui.root.plan is not None
        codes = [event.code for event in ui.root.plan.report.events]
        await ui.press("inspect")
        inspection = source_text(preview.inspection)
        assert "oversized" in inspection
        assert all(code in inspection for code in codes)
        if not codes:
            assert "No layout adaptations recorded." in inspection
        assert "`squid/bot/showcase/workbench.py`" in inspection
        assert_within_limits(commit_render(ui.root))
    async with sd.testing.stage(editor) as ui:
        await ui.press("small")
        await ui.press("inspect")
        assert "undo=True" in source_text(editor.inspection)
        assert_within_limits(commit_render(ui.root))
        await ui.press("hide-inspector")
        assert editor.inspection == ""


async def test_form_submission_is_one_undoable_edit() -> None:
    draft = BuildInput()
    editor = Workbench(draft)
    async with sd.testing.stage(editor) as ui:
        form = await ui.press("edit", expect="form")
        form.assert_within_limits()
        await form.submit(
            {"name": "Vault door", "dimensions": "5x5x4", "ticks": "24", "description": "A wider vault door."}
        )
        assert draft.build.title == "Vault door"
        assert draft.build.ticks == 24
        await ui.press("undo")
        assert draft.build == BuildSample()
        await ui.press("redo")
        assert draft.build.dimensions == "5x5x4"


async def test_invalid_form_keeps_draft_and_offers_prefilled_retry() -> None:
    draft = BuildInput()
    editor = Workbench(draft)
    async with sd.testing.stage(editor) as ui:
        form = await ui.press("edit", expect="form")
        attempt = await form.submit(
            {"name": "Vault door", "dimensions": "0x4x3", "ticks": "24", "description": "A wider vault door."}
        )
        assert draft.build == BuildSample()
        assert not editor.history.can_undo
        view = attempt.response.send_message.await_args.kwargs["view"]
        retry = sd.testing.query(view, select(discord.ui.Button)).all()[0].node
        opening = interaction_harness()
        await retry.callback(opening)
        modal = opening.response.send_modal.await_args.args[0]
        values = {
            match.node.custom_id: match.node.default
            for match in sd.testing.query(modal, select(discord.ui.TextInput)).all()
        }
        assert values["dimensions"] == "0x4x3"
        assert values["name"] == "Vault door"


@pytest.mark.parametrize("oversized", [False, True])
async def test_tag_picker_undo_and_redo_preserve_build_fields(oversized: bool) -> None:
    draft = BuildInput()
    draft.build = replace(draft.build, oversized=oversized)
    preview = BuildPreview(draft)
    async with sd.testing.stage(preview) as ui:
        await ui.press("tag-2")
        assert draft.tags.value == {"Flush", "Seamless"}
        with transaction():
            draft.build = replace(draft.build, title="New title")
        undo = await ui.press("local-undo")
        undo.response.send_message.assert_not_awaited()
        undo.followup.send.assert_not_awaited()
        assert draft.tags.value == {"Flush"}
        assert draft.build.title == "New title"
        assert_within_limits(commit_render(ui.root))
        redo = await ui.press("local-redo")
        redo.response.send_message.assert_not_awaited()
        redo.followup.send.assert_not_awaited()
        assert draft.tags.value == {"Flush", "Seamless"}
        await ui.press("tag-1")
        assert draft.tags.value == {"Seamless"}
        await ui.press("local-undo")
        assert draft.tags.value == {"Flush", "Seamless"}
    assert not preview.history.can_undo
    draft.close()


@pytest.mark.parametrize("remote_tag", ["Compact", "Seamless"])
async def test_tag_undo_preserves_remote_additions(remote_tag: str) -> None:
    draft = BuildInput()
    remote = Replica("remote", backend=LoroBackend())
    document = remote.open(draft.document.document_id)
    document.import_update(draft.document.export_since())
    preview = BuildPreview(draft)
    try:
        async with sd.testing.stage(preview) as ui:
            await ui.press("tag-2")
            with transaction():
                document.set("tags").add(remote_tag)
            update = document.export_since()
            draft.document.import_update(update)
            draft.document.import_update(update)
            await ui.press("local-undo")
            assert draft.tags.value == {"Flush", remote_tag}
            await ui.press("local-redo")
            assert draft.tags.value == {"Flush", "Seamless", remote_tag}
            document.import_update(draft.document.export_since())
            assert document.set("tags").value == draft.tags.value
    finally:
        remote.close()
        draft.close()


async def test_tag_undo_does_not_reverse_another_replicas_removal() -> None:
    draft = BuildInput()
    remote = Replica("remote", backend=LoroBackend())
    document = remote.open(draft.document.document_id)
    document.import_update(draft.document.export_since())
    preview = BuildPreview(draft)
    try:
        async with sd.testing.stage(preview) as ui:
            await ui.press("tag-1")
            with transaction():
                document.set("tags").discard("Flush")
            draft.document.import_update(document.export_since())
            await ui.press("local-undo")
            assert not draft.tags.value
    finally:
        remote.close()
        draft.close()


async def test_workbench_closes_its_replica() -> None:
    draft = BuildInput()
    editor = Workbench(draft)
    async with sd.testing.stage(editor) as ui:
        await ui.press("large")
        assert editor.history.can_undo
        assert not draft.replica.closed
    assert not editor.history.can_undo
    assert draft.replica.closed
