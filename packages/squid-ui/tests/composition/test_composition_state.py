"""Certified navigation observes ownership and commits only delivered positions."""

from dataclasses import replace

import squid_ui as sl
import squid_ui.ext.html
import squid_ui.ext.slack
from squid_ui.ext.discord.limits import V2Limits
from squid_ui.ext.discord.planning.discord import components_v2_target
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.interactions.ownership import Controlled
from squid_ui.pages import PagePosition
from squid_ui.planning import CompositionOptions, OccurrenceId, plan
from squid_ui.planning.pagination.materialized import TurnPage
from squid_ui.planning.pagination.navigation import default_nav
from squid_ui.planning.target import AdapterProfile
from squid_ui.presentation_state import PresentationState
from squid_ui.target_types import Axis
from tests.support.planning import retained_allocation

V2 = components_v2_target(AdapterProfile(DiscordAdapter, "test", ">=1"))
REGION = OccurrenceId(("root", "r"))
OPTIONS = CompositionOptions(automatic=True, partitions={REGION: (2, 4)})


def content() -> sl.semantic.Paginated:
    return sl.paginated(*(sl.paragraph(key, key=key) for key in "abcd"), key="r", title="R")


def test_v2_independent_pages_reject_a_combination_that_exceeds_the_shared_limit() -> None:
    left, right = (OccurrenceId(("root", key)) for key in ("left", "right"))
    document = tuple(
        sl.paginated(sl.paragraph(key), sl.paragraph("x" * 125), key=key, title=key) for key in ("left", "right")
    )
    target = replace(V2, limits=V2Limits(total_text=235))
    options = CompositionOptions(automatic=True, partitions={left: (1, 2), right: (1, 2)})
    result = plan(document, target=target, nav=default_nav, composition=options)
    assert result.certificate is sl.planning.CertificateScope.VIEW


def test_deleted_anchor_recovers_after_repartition_and_stages_history() -> None:
    session = PresentationState()
    first = plan(
        content(),
        target=V2,
        session=session,
        nav=default_nav,
        positions={"$/r": PagePosition(page=1)},
        composition=OPTIONS,
    )
    session.apply_updates(first.session_updates)
    updated = sl.paginated(*(sl.paragraph(key, key=key) for key in "adb"), key="r", title="R")
    second = plan(
        updated,
        target=V2,
        session=session,
        nav=default_nav,
        composition=CompositionOptions(automatic=True, partitions={REGION: (2, 3)}),
    )
    assert second.report.regions[0].anchor == "d"
    assert second.scene.pagers[0].page == 0
    assert session.cursor("$/r").position.anchor == "c"
    session.apply_updates(second.session_updates)
    assert session.cursor("$/r").position == PagePosition("d", 0)
    assert session.cursor("$/r").source_order == ("a", "d", "b")


async def test_controlled_negative_page_dispatches_without_cursor_writes() -> None:
    selected: list[int] = []

    async def change(event: sl.PageEvent) -> None:
        selected.append(event.page)

    session = PresentationState()
    node = replace(content(), page=Controlled(-1, change))
    result = plan(node, target=V2, session=session, nav=default_nav, composition=OPTIONS)
    assert result.scene.pagers[0].page == 1
    session.apply_updates(result.session_updates)
    assert not session.cursors
    assert selected == []


def test_document_assets_share_attachment_capacity_with_downloads() -> None:
    asset = sl.file(b"payload", filename="shared.txt")
    node = sl.paginated(sl.download(asset, key="download"), key="r", title="Files")
    result = plan(sl.Document((node,), assets=(asset,)), target=V2, nav=default_nav)
    assert len(result.scene.assets) == 1
    assert result.cost.get(Axis.ATTACHMENTS) == 1


def test_changed_callback_rebuilds_bindings_in_a_retained_owner() -> None:
    async def first(event: sl.PageEvent) -> None:
        pass

    async def second(event: sl.PageEvent) -> None:
        pass

    session = PresentationState()
    original = replace(content(), page=Controlled(0, first))
    old = plan(original, target=V2, session=session, nav=default_nav, composition=OPTIONS)
    session.apply_updates(old.session_updates)
    changed = plan(
        replace(original, page=Controlled(0, second)),
        target=V2,
        session=session,
        nav=default_nav,
        composition=OPTIONS,
    )
    assert retained_allocation(changed) is not retained_allocation(old)
    binding = changed.bindings["__cursor_next.$/r"]
    assert isinstance(binding.handler, TurnPage)
    assert isinstance(binding.handler.commit.owner, Controlled)
    assert binding.handler.commit.owner.on_change is second
