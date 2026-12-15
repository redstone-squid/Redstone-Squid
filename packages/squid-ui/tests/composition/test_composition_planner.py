"""Fixed composition is a public, explicit alternative to legacy planning."""

from dataclasses import replace

import pytest

import squid_ui as ui
import squid_ui.ext.html
import squid_ui.ext.slack
from squid_ui.ext.discord.limits import V2Limits
from squid_ui.ext.discord.planning.discord import components_v2_target
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.ext.html import scene as html_scene
from squid_ui.ext.slack.limits import SlackAxis
from squid_ui.ext.slack.target_types import SlackAdapter
from squid_ui.planning import CompositionOptions, CompositionRejectedError, ExactPlanCache, PartitionHintCache
from squid_ui.planning.composition import CapacityExceeded, OccurrenceId
from squid_ui.planning.resources import ResourceCost
from squid_ui.planning.target import AdapterProfile
from squid_ui.presentation_state import PresentationState
from squid_ui.target_types import Axis

V2 = components_v2_target(AdapterProfile(DiscordAdapter, "composition.discord", ">=1"))
SLACK = squid_ui.ext.slack.message_target(adapter=AdapterProfile(SlackAdapter, "composition.slack", ">=1"))


def test_failed_explicit_choice_is_not_a_claim_of_unsolvability() -> None:
    table = ui.table(
        ui.columns(ui.column("Column", key="column")),
        ui.table_row("a", key="a"),
        ui.table_row("b", key="b"),
        key="table",
    )
    content = table.budget(limits={SlackAxis.BLOCKS: 1})
    path = OccurrenceId(("root", "@0", "table"))
    with pytest.raises(CompositionRejectedError) as caught:
        ui.planning.plan(content, target=SLACK, composition=CompositionOptions({path: "records"}))
    assert any(isinstance(violation, CapacityExceeded) for violation in caught.value.violations)
    assert (
        ui.planning.plan(content, target=SLACK, composition=CompositionOptions({path: "table"})).cost.get(
            SlackAxis.BLOCKS
        )
        == 1
    )


def test_platform_reservation_remains_mandatory() -> None:
    with pytest.raises(CompositionRejectedError):
        ui.planning.plan(
            ui.paragraph("four"),
            target=replace(V2, limits=V2Limits(total_text=4)),
            reservation=ResourceCost({Axis.DISPLAY_TEXT: 1}),
            composition=CompositionOptions(),
        )


def test_opt_in_does_not_replay_a_cached_callback_or_publish_session_state() -> None:
    async def first(event: ui.PressEvent[object]) -> None:
        pytest.fail("planning invoked first handler")

    async def second(event: ui.PressEvent[object]) -> None:
        pytest.fail("planning invoked second handler")

    cache, snapshot = PartitionHintCache(), ExactPlanCache[html_scene.HtmlBody]()
    session = PresentationState()
    for handler in (first, second):
        result = ui.planning.plan(
            ui.actions(ui.action("Open", handler, key="open"), key="actions", overflow="menu"),
            target=squid_ui.ext.html.target(),
            composition=CompositionOptions(),
            cache=cache,
            snapshot=snapshot,
            session=session,
        )
        assert next(iter(result.bindings.values())).handler is handler
        assert not result.metrics.cache_hit and not result.session_updates
    assert session.revision == 0
