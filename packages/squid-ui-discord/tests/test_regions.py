"""Joint region allocation bounds every reachable page, including nested pagers."""

from itertools import product
from typing import override

import discord
import pytest

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid_ui.errors import UnsolvableLayoutError
from squid_ui.ext.discord import DISCORD_V2_DPY27
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import assert_within_limits, commit_render, http_error, interaction_harness
from squid_ui.pages import PagePosition
from squid_ui.planning import plan
from squid_ui.planning.pagination.navigation import default_nav
from squid_ui.planning.resources import ResourceCost
from squid_ui.planning.target import Target
from squid_ui.presentation_state import PresentationState
from squid_ui.target_types import Axis


def target(components: int) -> Target:
    return DISCORD_V2_DPY27.reserve(ResourceCost({Axis.COMPONENTS: 40 - components}))


def region(key: str, count: int) -> sl.semantic.Paginated:
    return sl.paginated(*(sl.paragraph(f"{key}-{index}", key=str(index)) for index in range(count)), key=key, title=key)


def test_siblings_have_independent_stable_allocations() -> None:
    document = (region("left", 6), region("right", 6))
    first = plan(document, target=target(10), nav=default_nav)
    assert [item.pages for item in first.report.regions] == [6, 6]
    for left, right in ((0, 5), (5, 0), (2, 3)):
        current = plan(
            document,
            target=target(10),
            nav=default_nav,
            positions={"$/left": PagePosition(page=left), "$/right": PagePosition(page=right)},
        )
        assert current.cost == first.cost
        assert current.cost.get(Axis.COMPONENTS) == 10
        assert [item.page for item in current.report.regions] == [left, right]
        assert [item.allocation for item in current.report.regions] == [
            item.allocation for item in first.report.regions
        ]


@pytest.mark.parametrize(("left", "right", "capacity"), [(5, 5, 10), (6, 6, 11), (7, 5, 10), (4, 7, 9)])
def test_small_allocations_match_exhaustive_page_capacity_oracle(left: int, right: int, capacity: int) -> None:
    def options(count: int) -> list[tuple[int, int]]:
        return [(count, 0), *((size + 4, (count + size - 1) // size - 1) for size in range(1, count))]

    feasible = [a[1] + b[1] for a, b in product(options(left), options(right)) if a[0] + b[0] <= capacity]
    if not feasible:
        with pytest.raises(UnsolvableLayoutError):
            plan((region("left", left), region("right", right)), target=target(capacity), nav=default_nav)
    else:
        result = plan((region("left", left), region("right", right)), target=target(capacity), nav=default_nav)
        turns = sum(item.pages - 1 for item in result.report.regions)
        assert turns >= min(feasible)
        assert result.report.search is not None
        if result.report.search.optimal:
            assert turns == min(feasible)
        assert result.cost.within(target(capacity).capacities)


class RegionScreen(sl.Component[ComponentsV2Target, sd.Request]):
    @override
    def render(self) -> tuple[sl.LayoutNode[ComponentsV2Target, sd.Request], ...]:
        return region("left", 6), region("right", 6)


async def test_mounted_region_turns_keep_sibling_position_and_survive_failed_delivery() -> None:
    root = sd.MessageRoot(RegionScreen(), access=sd.Everyone(), target=target(10), timeout=None)
    view = commit_render(root)
    assert_within_limits(view)
    generation = root.generation
    handlers = root.snapshot().handler_keys
    allocation = root.presentation.region_layout
    retained = root.presentation.retained_composition
    cursors = dict(root.presentation.cursors)
    failed = interaction_harness()
    failed.response.edit_message.error = http_error(503)
    with pytest.raises(discord.HTTPException):
        await root.dispatch("__cursor_next.$/left", failed, generation=generation)
    assert root.generation == generation
    assert root.snapshot().handler_keys == handlers
    assert root.presentation.region_layout == allocation
    assert root.presentation.retained_composition is retained
    assert root.presentation.cursors == cursors
    retry = interaction_harness()
    await root.dispatch("__cursor_next.$/left", retry, generation=generation)
    assert root.presentation.cursor("$/left").position.page == 1
    assert root.presentation.cursor("$/right").position.page == 0
    assert retained is not None
    assert root.presentation.retained_composition is not None
    assert root.presentation.retained_composition.allocation is retained.allocation
    assert len(retry.edits) == 1
    assert_within_limits(retry.edits[0].kwargs["view"])


def test_allocation_is_committed_only_after_delivery_and_reused_for_page_turns() -> None:
    session = PresentationState()
    document = (region("left", 6), region("right", 6))
    first = plan(document, target=target(10), nav=default_nav, session=session)
    assert session.region_layout is None
    session.apply_updates(first.session_updates)
    allocation = session.region_layout
    assert allocation is not None
    for index in range(6):
        current = plan(
            document,
            target=target(10),
            nav=default_nav,
            session=session,
            positions={"$/left": PagePosition(page=index)},
        )
        session.apply_updates(current.session_updates)
        assert session.region_layout == allocation
        assert current.report.regions[1].page == 0
