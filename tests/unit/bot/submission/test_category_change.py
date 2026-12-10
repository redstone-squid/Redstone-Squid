"""The moderator reviews a new category and its subtype facts before saving."""

from unittest.mock import AsyncMock

import squid_ui.ext.discord as sd
from squid.bot.submission.ui.category_change import BuildCategoryEditor
from squid.core.builds.application.category_edits import BuildCategoryChange
from squid.core.builds.application.edit_schema import ExtenderChanges
from squid.core.builds.domain import BuildCategory
from squid.core.builds.models import Door
from squid.core.edits.application import EditRunner
from squid_reactivity import transaction
from squid_ui.ext.discord.testing import assert_within_limits, commit_render, payload_texts
from tests.support.build_edit_runner import build_edit_actor
from tests.support.discord import FakeClient
from tests.support.services import bot_application


def test_category_preview_keeps_old_facts_visible_and_shows_destination_facts() -> None:
    screen = BuildCategoryEditor(
        Door(id=7, width=8, door_width=3),
        FakeClient.serving(bot_application(edits=AsyncMock(spec=EditRunner))),
        build_edit_actor,
        AsyncMock(),
    )
    with transaction():
        screen.change = BuildCategoryChange(
            category=BuildCategory.EXTENDER, extender=ExtenderChanges(extension_length=5)
        )
    payload = commit_render(sd.MessageRoot(screen, access=sd.Owner(7), timeout=None))
    assert_within_limits(payload)
    text = "\n".join(payload_texts(payload))
    assert "Current build kind: Door" in text
    assert "Opening width: 3" in text
    assert "New build kind: Extender" in text
    assert "Extension length: 5" in text
