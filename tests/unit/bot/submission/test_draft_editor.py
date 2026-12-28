"""The private draft panel behind /submit and the saved drafts list.

The panel uses the draft's pinned form schema, saves answers against the revision the submitter
was looking at, and shows each stage of the submission lifecycle. Section editors, the files
editor, and the preview are separate messages that share the panel's DraftWorkspace.
"""

from dataclasses import replace
from unittest.mock import AsyncMock

import pytest

import squid_ui as ui
from squid.bot.submission.build_card import build_card
from squid.bot.submission.ui.drafts.category import DraftCategoryScreen
from squid.bot.submission.ui.drafts.panel import DraftEditorScreen
from squid.core.actors import Actor, UserActor
from squid.core.edits.domain import (
    EditTarget,
    Revision,
    RevisionConflictError,
)
from squid.core.submissions.errors import DraftAccessDeniedError
from squid_reactivity import transaction
from squid_reactivity.topics import LocalTopicBus
from squid_ui.content.text import source_text
from squid_ui.testing import find, find_all, render_tree, texts
from tests.support.discord import FakeClient
from tests.support.draft_editor import open_editor, setup


@pytest.mark.parametrize(
    "actor",
    [
        UserActor(account_id=99, discord_user_id=123, is_bot_owner=True),
        UserActor(account_id=99, discord_user_id=123, guild_id=456, discord_role_ids=frozenset({789})),
    ],
)
async def test_staff_authority_survives_open_refresh_save_and_submit(
    actor: Actor, monkeypatch: pytest.MonkeyPatch
) -> None:
    application, drafts = setup()
    drafts.required_actor = actor
    resolve_actor = AsyncMock(return_value=actor)
    files = AsyncMock(return_value=())
    status = AsyncMock(return_value=None)
    submit = AsyncMock()
    monkeypatch.setattr(application.submission_intake, "list", files)
    monkeypatch.setattr(application.submission_finalization, "status", status)
    monkeypatch.setattr(application.submission_finalization, "submit", submit)
    draft_id = drafts.current.snapshot.id
    editor = await DraftEditorScreen.load(
        FakeClient.serving(application),
        draft_id,
        changes=LocalTopicBus().topic("submission_draft", str(draft_id)),
        resolve_actor=resolve_actor,
        render_card=build_card,
    )
    ws = editor.workspace
    await ws.projection.reload()
    with transaction() as tx:
        await ws.save_values(tx, {"description": "Staff correction"})
    await ws.projection.reload()
    await ws.submit()

    assert ws.draft.snapshot.owner_account_id == 7
    assert drafts.actors
    assert all(seen == actor for seen in drafts.actors)
    assert drafts.changes[0].client_instance_id == "versioned-editor"
    for call in (*files.await_args_list, *status.await_args_list):
        assert call.args == (draft_id,)
    submit.assert_awaited_once_with(draft_id, locale=None)

    # The same open workspace must stop using staff authority after it is revoked.
    resolve_actor.return_value = UserActor(account_id=99, discord_user_id=123, guild_id=456)
    with pytest.raises(DraftAccessDeniedError):
        await ws.reload()
    revision = drafts.current.snapshot.revision
    with transaction() as tx:
        await ws.save_values(tx, {"description": "No longer authorized"})
    assert drafts.current.snapshot.revision == revision


async def test_stale_modal_does_not_overwrite_a_newer_edit() -> None:
    application, drafts = setup()
    ws = (await open_editor(application, drafts)).workspace
    base_revision = ws.draft.snapshot.revision
    with transaction() as tx:
        await ws.save_values(tx, {"display_name": "Newer value"})
    with transaction() as tx:
        await ws.save_values(tx, {"display_name": "Stale modal"}, base_revision=base_revision)
    assert ws.draft.snapshot.answers["display_name"] == "Newer value"
    assert (
        source_text(ws.notice)
        == RevisionConflictError(Revision(EditTarget.draft(drafts.current.snapshot.id), 0), 1).public_detail()
    )


async def test_public_visibility_reveals_required_license_and_permission() -> None:
    application, drafts = setup()
    assert (await open_editor(application, drafts)).workspace.section("files") is None
    drafts.current = replace(drafts.current, has_schematic=True)
    ws = (await open_editor(application, drafts)).workspace
    rights = ws.section("files")
    assert rights is not None
    assert [field.id for field in rights.fields] == ["schematic_visibility"]
    with transaction() as tx:
        await ws.save_values(tx, {"schematic_visibility": "public_download"})
    rights = ws.section("files")
    assert rights is not None
    assert [field.id for field in rights.fields] == [
        "schematic_visibility",
        "schematic_license",
        "rights_attestation",
    ]


async def test_answer_history_reverses_saved_values_without_reverting_other_fields() -> None:
    application, drafts = setup()
    editor = await open_editor(application, drafts)
    with transaction() as tx:
        await editor.workspace.save_values(tx, {"display_name": "Saved name"})
    assert len(editor.workspace.edits.undoable) == 1
    assert await editor.workspace.edits.undo() is not None
    assert drafts.current.snapshot.answers.get("display_name") is None
    assert await editor.workspace.edits.redo() is not None
    assert drafts.current.snapshot.answers["display_name"] == "Saved name"


async def test_changing_the_category_names_the_answers_it_deletes() -> None:
    application, drafts = setup("door")
    ws = (await open_editor(application, drafts)).workspace
    with transaction() as tx:
        await ws.save_values(tx, {"display_name": "Kept", "opening_width": 3})
    screen = DraftCategoryScreen(ws)
    screen.chosen = "other"
    shown = "\n".join(texts(render_tree(screen)))
    assert "will be deleted: Opening" in shown
    assert "Build name" not in shown
    await ws.change_category("other")
    assert ws.category == "other"
    assert dict(ws.draft.snapshot.answers) == {"display_name": "Kept"}


async def test_editors_change_answers_but_cannot_submit() -> None:
    application, drafts = setup()
    drafts.current = replace(drafts.current, editor_account_ids=frozenset({8}))
    owner = await open_editor(application, drafts)
    editor = await open_editor(application, drafts, actor=8)

    overview = render_tree(editor)
    assert "The owner submits it." in "\n".join(texts(overview))
    assert find(render_tree(owner), ui.semantic.Action, key="submit")
    assert not find_all(overview, ui.semantic.Action, key="submit")
    assert find(overview, ui.semantic.Action, key="editors")
