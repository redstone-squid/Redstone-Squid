import logging
from typing import Any

import pytest

import squid_ui as ui
import squid_ui.ext.html
import squid_ui.ext.slack
from squid_ui import scene
from squid_ui.ext.discord.planning.discord import classic_target, components_v2_target
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.ext.slack.target_types import SlackAdapter
from squid_ui.interactions.handlers import FrontendHandler, handlers
from squid_ui.planning import (
    CompositionOptions,
    CompositionSearchExhaustedError,
)
from squid_ui.planning.composition import CertificateScope, OccurrenceId
from squid_ui.planning.target import AdapterProfile, Target
from squid_ui.presentation_state import PresentationState
from tests.support.planning import retained_allocation

V2 = components_v2_target(AdapterProfile(DiscordAdapter, "joint.discord", ">=1"))
SLACK = squid_ui.ext.slack.message_target(adapter=AdapterProfile(SlackAdapter, "joint.slack", ">=1"))


@pytest.mark.parametrize("target", [V2, SLACK, squid_ui.ext.html.target()], ids=["v2", "slack", "html"])
def test_public_automatic_planning_and_page_selection[BodyT: scene.Body](target: Target[Any, BodyT, Any, Any]) -> None:
    node = ui.paginated(
        ui.table(
            ui.columns(ui.column("Name", key="name")),
            *(ui.table_row(f"Row {i}", key=str(i)) for i in range(3)),
            key="table",
        ),
        key="r",
        title="R",
    )
    identity = OccurrenceId(("root", "r"))
    options = CompositionOptions(automatic=True, partitions={identity: (1, 3)}, pages={identity: 1})
    result = ui.planning.plan(node, target=target, composition=options)
    assert result.report.search is not None and result.report.search.optimal
    assert result.certificate is CertificateScope.FAMILY
    assert retained_allocation(result).regions[identity].cuts == (1, 3)
    assert (
        retained_allocation(result).regions[identity].anchors[0]
        != retained_allocation(result).regions[identity].anchors[1]
    )
    region = retained_allocation(result).regions[identity]
    assert [ref.keys[-2] for ref in region.source_order] == ["0", "1", "2"]
    assert {ref.keys[-2] for ref in region.anchors[1]} == {"1", "2"}
    assert "Row 1" in scene.Codec.dumps(result.scene)
    first = result.for_page({identity: 0})
    assert "Row 0" in scene.Codec.dumps(first.scene)
    assert "Row 1" not in scene.Codec.dumps(first.scene)
    assert retained_allocation(first) is retained_allocation(result)
    assert first.report.search is result.report.search
    assert first.metrics.cache_hit
    assert first.metrics.work_used == first.metrics.target_evaluations == 0
    assert result.metrics.work_used > 0
    assert result.session_updates == first.session_updates == ()


def test_exhaustion_before_discovery_is_structured(caplog: pytest.LogCaptureFixture) -> None:
    with (
        caplog.at_level(logging.DEBUG, logger="squid_ui.planning.planner"),
        pytest.raises(CompositionSearchExhaustedError) as caught,
    ):
        ui.planning.plan(ui.paragraph("Body"), target=V2, composition=CompositionOptions(automatic=True, work_limit=1))
    assert caught.value.diagnostics.work_limit == 1
    assert len(caplog.records) == 1


def test_bindings_remain_page_local_and_no_state_is_published() -> None:
    async def first(event: ui.PressEvent[object]) -> None:
        pytest.fail("planning invoked a handler")

    async def second(event: ui.PressEvent[object]) -> None:
        pytest.fail("planning invoked a handler")

    node = ui.paginated(
        ui.actions(
            ui.action("First", handlers(FrontendHandler("joint.discord", first)), key="a"), key="first", overflow="menu"
        ),
        ui.actions(
            ui.action("Second", handlers(FrontendHandler("joint.discord", second)), key="b"),
            key="second",
            overflow="menu",
        ),
        key="r",
        title="R",
    )
    identity = OccurrenceId(("root", "r"))
    session = PresentationState()
    result = ui.planning.plan(
        node, target=V2, session=session, composition=CompositionOptions(automatic=True, partitions={identity: (1, 2)})
    )
    assert {binding.handler for binding in result.bindings.values()} == {FrontendHandler("joint.discord", first)}
    assert {binding.handler for binding in result.for_page({identity: 1}).bindings.values()} == {
        FrontendHandler("joint.discord", second)
    }
    assert session.revision == 0
    assert result.session_updates
    assert not session.cursors


@pytest.mark.parametrize("target", [classic_target(V2.adapter), SLACK])
def test_shared_downloads_retain_the_delivery_asset(target: Any) -> None:
    asset = ui.file(b"report contents", filename="report.txt")
    result = ui.planning.plan(
        ui.download(asset, label="Report", key="report"),
        target=target,
        composition=CompositionOptions(automatic=True),
    )

    assert result.asset(asset.key) is asset
    assert result.scene.assets == (scene.Asset(key=asset.key, name=asset.name, media_type=asset.media_type),)
    assert "Report" in scene.Codec.dumps(result.scene)
