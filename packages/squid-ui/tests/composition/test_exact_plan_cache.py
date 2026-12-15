"""Computed candidates and delivered generations have independent lifetimes."""

from unittest.mock import patch

from hypothesis import given, settings
from hypothesis import strategies as st

import squid_ui as ui
from squid_ui.ext.discord import DISCORD_V2_DPY27
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.planning import CompositionOptions, ExactPlanCache, OccurrenceId, plan
from squid_ui.planning.result import PlanReuse
from squid_ui.presentation_state import PresentationState


def test_exact_replay_skips_preparation_and_only_delivery_commits() -> None:
    document = ui.Document((ui.paragraph("Hello"),))
    session = PresentationState()
    snapshot = ExactPlanCache[discord_scene.ComponentsV2]()
    first = plan(document, target=DISCORD_V2_DPY27, session=session, snapshot=snapshot)
    assert snapshot.committed is None
    with patch("squid_ui.planning.planner.prepare_composition", side_effect=AssertionError):
        retry = plan(document, target=DISCORD_V2_DPY27, session=session, snapshot=snapshot)
    assert retry.metrics.reuse is PlanReuse.EXACT
    assert snapshot.committed is None
    session.apply_updates(retry.session_updates)
    snapshot.commit(retry, session)
    assert snapshot.committed is retry
    replay = plan(document, target=DISCORD_V2_DPY27, session=session, snapshot=snapshot)
    assert replay.metrics.reuse is PlanReuse.EXACT
    # An older in-flight result cannot be promoted as the current candidate.
    snapshot.commit(first, session)
    assert snapshot.committed is None
    snapshot.clear()
    assert snapshot.fingerprints.snapshot().entries == 0


@settings(max_examples=30, deadline=None)
@given(st.lists(st.tuples(st.integers(0, 4), st.booleans(), st.integers(0, 1), st.booleans()), min_size=1, max_size=12))
def test_generated_edits_match_cold_planning(edits: list[tuple[int, bool, int, bool]]) -> None:
    sessions = (PresentationState(), PresentationState())
    snapshots = (
        ExactPlanCache[discord_scene.ComponentsV2](),
        ExactPlanCache[discord_scene.ComponentsV2](reuse=False),
    )
    for version, reverse, page, delivered in edits:
        children = tuple(ui.paragraph(f"Item {key}: {version}", key=str(key)) for key in range(2))
        if reverse:
            children = children[::-1]
        document = ui.Document((ui.paginated(*children, key="r", title="Region"),))
        options = CompositionOptions(
            automatic=True,
            partitions={OccurrenceId(("root", "r")): (1, 2)},
            pages={OccurrenceId(("root", "r")): page},
        )
        results = [
            plan(document, target=DISCORD_V2_DPY27, session=session, snapshot=snapshot, composition=options)
            for session, snapshot in zip(sessions, snapshots, strict=True)
        ]
        cached, cold = results
        assert cached.scene == cold.scene
        assert cached.report.events == cold.report.events
        assert cached.report.regions == cold.report.regions
        assert cached.cost == cold.cost
        assert cached.effects == cold.effects
        assert cached.resources == cold.resources
        assert cached.bindings.keys() == cold.bindings.keys()
        if delivered:
            for session, snapshot, result in zip(sessions, snapshots, results, strict=True):
                session.apply_updates(result.session_updates)
                snapshot.commit(result, session)
        assert sessions[0].cursors == sessions[1].cursors
