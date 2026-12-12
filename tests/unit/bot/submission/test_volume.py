"""Measure the whole cycle and save size answers as a single edit."""

import pytest

from squid.bot.submission.ui.volume import VolumeScreen
from squid.core.builds.domain.volume import WiringVolume
from squid_ui.ext.discord.testing import stage
from tests.unit.bot.submission.test_draft_editor import open_editor, setup

CYCLE = {"open": "0 0 0 2 2 0", "closed": "-1 0 0 1 1 0", "motion": "1 3 0 1 1 1\n2 1 0 0 2 1"}


def test_cumulative_extents_count_each_axis_once() -> None:
    assert WiringVolume.from_cycle(CYCLE).volume == 4 * 4 * 2
    with_hall = {**CYCLE, "open_hallway": "3 0 0 3 0 0"}
    assert WiringVolume.from_cycle(with_hall).volume == 5 * 4 * 2
    result = WiringVolume.from_cycle({**with_hall, "entities": "3 3 1 4.1 4.2 2"})
    # 5.1 x 4.2 x 2 is 42.84. Only the product rounds up.
    assert result.volume == 43
    assert result.answers()["dimensions_approximate"] is True


@pytest.mark.parametrize("value", ["", "0 0 0", "1.5 0 0 1 0 0", "0 0 0 1e50000 2 3"])
def test_wiring_requires_two_integer_corners_per_phase(value: str) -> None:
    with pytest.raises(ValueError, match="motion"):
        WiringVolume.from_cycle({**CYCLE, "motion": value})


async def test_measurement_requires_review_before_replacing_answers() -> None:
    app, drafts = setup("door")
    editor = await open_editor(app, drafts)
    async with stage(VolumeScreen(editor.workspace)) as ui:
        form = await ui.press("measure", expect="form")
        await form.submit(CYCLE)
        assert any("32 cubic blocks" in text for text in ui.texts())
        assert not drafts.changes
        await ui.press("apply")
    assert len(drafts.changes) == 1
    assert drafts.current.snapshot.answers["capture_depth"] == 2
    assert drafts.current.snapshot.answers["reported_volume"] == 32
