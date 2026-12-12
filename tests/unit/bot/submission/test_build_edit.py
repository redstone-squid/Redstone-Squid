"""Editing a saved build through the build form's sections, staged until the user applies them."""

from typing import Any, cast
from unittest.mock import AsyncMock, Mock

import squid_ui as sl
from squid.bot.submission.ui.build_edit import BuildEditScreen
from squid.core.builds.application import BuildService
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.credits import name_credits
from squid.core.builds.models import Build, Door
from squid_reactivity import transaction
from squid_ui.testing import texts
from tests.support.build_edit_runner import BuildEditRecorder, build_edit_actor, edit_workspace
from tests.support.discord import FakeClient
from tests.support.services import bot_application


def editor(build: Build, *, showcase_only: bool = False) -> BuildEditScreen:
    return BuildEditScreen(
        build,
        FakeClient.serving(
            bot_application(builds=cast(BuildService, AsyncMock(spec=BuildService)), edits=BuildEditRecorder())
        ),
        edit_workspace(build, showcase_only=showcase_only),
        actor=build_edit_actor,
        authorize=AsyncMock(return_value=True),
        render_build=Mock(return_value=sl.paragraph("Preview")),
        refresh_posts=AsyncMock(),
    )


def rendered(screen: BuildEditScreen) -> str:
    return "\n".join(texts(screen.render()))


def _door(**values: Any) -> Door:
    if "creators_ign" in values:
        values["credits"] = name_credits(values.pop("creators_ign"), legacy=True)
    return Door(id=1, submission_status=BuildStatus.APPROVED, submitter_account_id=1, **values)


async def test_changes_stay_staged_and_undo_steps_back_through_them() -> None:
    build = _door(description="1.20")
    workspace = editor(build).workspace
    assert workspace.answers["description"] == "1.20"

    with transaction() as tx:
        await workspace.save_values(tx, {"description": "1.21"})
    with transaction() as tx:
        await workspace.save_values(tx, {"credits": [credit.to_json() for credit in name_credits(["Alice", "Bob"])]})

    assert workspace.changes() == {
        "description": "1.21",
        "credits": [credit.to_json() for credit in name_credits(["Alice", "Bob"])],
    }
    assert build.description == "1.20"
    assert build.creators_ign == []
    assert workspace.answers["credits"] == [credit.to_json() for credit in name_credits(["Alice", "Bob"])]
    await workspace.history.undo()
    assert workspace.changes() == {"description": "1.21"}
    assert workspace.answers["credits"] == []
    assert workspace.answers["description"] == "1.21"


async def test_an_invalid_value_stages_nothing_and_says_why() -> None:
    workspace = editor(_door()).workspace

    with transaction() as tx:
        await workspace.save_values(tx, {"display_name": "x" * 500})

    assert workspace.changes() == {}
    assert "Too long" in sl.text.source_text(workspace.notice)


async def test_review_lists_only_changed_fields_including_cleared_ones() -> None:
    screen = editor(_door(description="1.20", creators_ign=["Alice"], completion_time="2024"))
    await screen.projection.reload()
    assert screen.workspace.prefill({"description": None}) is None
    screen.confirming = True

    review = rendered(screen)

    assert "Description: *Not set*" in review
    assert "Alice" not in review
    assert "2024" not in review
