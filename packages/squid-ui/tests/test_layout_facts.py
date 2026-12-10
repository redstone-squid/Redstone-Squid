"""Layout facts preserve source types, fragment coverage, and capture identity."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

import pytest

import squid_ui as sl
import squid_ui.ext.html as html
from squid_ui.authoring.semantic import ListItem
from squid_ui.ext.discord import testing as discord_testing
from squid_ui.planning import CompositionOptions, plan
from squid_ui.selectors import Match, TreeIndex, select


def test_complete_snapshot_reports_pages_queries_and_all_locations() -> None:
    document = sl.bullets(*(sl.bullet(str(i), key=f"item-{i}") for i in range(23)), key="results", group_size=10)
    result = plan(document, target=html.target(), inspect_layout=True, session=sl.runtime.PresentationState())
    ctx = result.layout
    assert ctx is not None
    region = ctx.region(sl.region_ref("results"))
    assert region.page_count == sl.Known(3)
    assert region.group_count == sl.Known(3)
    assert ctx.authored.query(select(ListItem)).count() == 23
    assert ctx.visible.query(select(ListItem)).count() == 10
    positions = ctx.locate(sl.element_ref(ListItem, "item-21"))
    assert positions.complete
    assert len(positions.fragments) == 1
    location = positions.fragments[0]
    assert location.page.coordinates[-1].number == sl.Known(3)
    assert not location.visible
    later = result.for_page({region.identity: 2})
    assert later.layout is not None
    assert later.layout.visible.query(select(ListItem)).count() == 3
    assert later.layout.locate(sl.element_ref(ListItem, "item-21")).fragments[0].visible
    old_match = ctx.authored.query(select(ListItem).key("item-21")).one()
    assert ctx.locate(old_match) == positions
    with pytest.raises(ValueError, match="different tree index"):
        later.layout.locate(old_match)
    other = plan(document, target=html.target(), inspect_layout=True)
    assert other.layout is not None
    with pytest.raises(ValueError, match="different tree index"):
        other.layout.locate(old_match)
    assert ctx.locate(sl.element_ref(ListItem, "absent")) == sl.Locations((), complete=True)


def test_concurrent_first_layout_queries_produce_matches_from_one_capture() -> None:
    result = plan(sl.bullets(sl.bullet("entry", key="item"), key="entries"), target=html.target(), inspect_layout=True)
    layout = result.layout
    assert layout is not None
    barrier = Barrier(2, timeout=5)
    capture = TreeIndex.capture

    def build(
        matches: tuple[Match[object], ...], parents: tuple[int | None, ...], ends: tuple[int, ...], token: object
    ) -> TreeIndex:
        barrier.wait()
        return capture(matches, parents, ends, token)

    with patch.object(TreeIndex, "capture", side_effect=build), ThreadPoolExecutor(2) as workers:
        queries = [workers.submit(layout.authored.query, select(ListItem)) for _ in range(2)]
        matches = [query.result().one() for query in queries]
    for match in matches:
        assert layout.locate(match).fragments[0].visible


def test_fragmented_source_is_one_query_match_with_several_locations() -> None:
    result = plan(
        sl.bullets(sl.bullet("x" * 6000, key="long"), key="results"),
        target=discord_testing.target_profile("fragments"),
        inspect_layout=True,
    )
    assert result.layout is not None
    ctx = result.layout
    assert ctx.authored.query(select(ListItem)).count() == 1
    locations = ctx.locate(sl.element_ref(ListItem, "long"))
    assert locations.complete and len(locations.fragments) > 1
    indices = {loc.page.coordinates[-1].index.require() for loc in locations.fragments}
    assert len(indices) > 1
    assert isinstance(ctx.region(sl.region_ref("results")).group_count, sl.Unknown)


def test_unsupported_exact_facts_fail_explicitly() -> None:
    fact = sl.Unknown(sl.UnknownReason.UNLOADED, "item details have not loaded")
    with pytest.raises(sl.FactUnavailableError, match="item details") as error:
        fact.require()
    assert error.value.fact is fact
    assert sl.Known(None).require() is None


def test_empty_grouped_flow_has_no_selected_content_page() -> None:
    result = plan(sl.bullets(key="empty", group_size=10), target=html.target(), inspect_layout=True)
    assert result.layout is not None
    facts = result.layout.region(sl.region_ref("empty"))
    assert facts.group_count == sl.Known(0)
    assert facts.page_count == sl.Known(0)
    assert facts.selection == sl.Known(None)


def test_inspecting_a_flat_discord_message_preserves_its_plan() -> None:
    document = sl.bullets(sl.bullet("First", key="item"), key="results")
    target = discord_testing.target_profile("flat")
    ordinary = plan(document, target=target)
    inspected = plan(document, target=target, inspect_layout=True)

    assert ordinary.layout is None
    assert inspected.layout is not None
    assert inspected.layout.visible.query(select(ListItem).key("item")).count() == 1
    assert inspected.scene == ordinary.scene
    assert inspected.cost == ordinary.cost


def test_composed_pager_routes_preserve_authored_key_boundaries() -> None:
    document = sl.Document(
        (
            sl.bullets("One", "Two", key="a/b", group_size=1),
            sl.section(sl.bullets("Three", "Four", key="b", group_size=1), key="a"),
        )
    )
    result = plan(
        document,
        target=discord_testing.target_profile("paths"),
        composition=CompositionOptions(automatic=True),
        inspect_layout=True,
    )
    assert result.layout is not None
    flat = result.layout.region(sl.region_ref("a/b")).navigation
    nested = result.layout.region(sl.region_ref("a", "b")).navigation
    assert flat is not None and nested is not None
    assert isinstance(flat.on_next, str) and isinstance(nested.on_next, str)
    assert flat.on_next != nested.on_next
