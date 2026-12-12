"""Candidate menus show results beyond the option limit of a single menu."""

from uuid import uuid4

from squid.bot.submission.ui.inference import InferenceCandidatesScreen
from squid.core.builds.domain import BuildSpec
from squid.core.submissions.application.inference_runs import InferenceCandidate
from squid_ui.ext.discord.testing import stage


async def test_open_applies_only_to_a_candidate_on_the_visible_page() -> None:
    run_id = uuid4()
    candidates = tuple(InferenceCandidate(uuid4(), run_id, 7, BuildSpec(), ()) for _ in range(31))
    screen = InferenceCandidatesScreen(run_id, candidates)
    async with stage(screen) as ui:
        first = ui.control("candidate").payload["options"]
        assert [option["value"] for option in first] == [str(item.id) for item in candidates[:25]]
        await ui.select("candidate", [str(candidates[0].id)])
        assert ui.is_visible("open")
        await ui.press(selector='Button[label="Next"]')
        assert "open" not in ui.root.snapshot().handler_keys
        last = ui.control("candidate").payload["options"]
        assert [option["value"] for option in last] == [str(item.id) for item in candidates[25:]]
        await ui.select("candidate", [str(candidates[-1].id)])
        assert ui.is_visible("open")
        ui.assert_within_limits()
