"""Budgets and break annotations on native nodes retain their authored constraints."""

import pytest

import squid_ui as sl
from squid_ui.errors import LayoutInvariantError
from squid_ui.ext.discord.limits import V2Limits
from squid_ui.ext.discord.planning.discord import classic_target, components_v2_target
from squid_ui.ext.discord.primitives import nodes as native
from squid_ui.ext.discord.target_types import DiscordAdapter, DiscordTarget
from squid_ui.overflow import Never, Paginate, Truncate
from squid_ui.planning import CompositionOptions, OccurrenceId, plan
from squid_ui.planning.adapter import AdapterProfile
from squid_ui.planning.composition import CertificateScope
from squid_ui.planning.composition_search import CompositionInfeasibleError, CompositionUnsupportedError
from squid_ui.planning.resources import Axis
from squid_ui.presentation_state import PresentationState
from tests.support.planning import retained_allocation

ADAPTER = AdapterProfile(DiscordAdapter, "native-policies", "1")
TARGET = components_v2_target(ADAPTER)


def test_budget_on_a_native_node_keeps_finite_stretch_and_authored_shortening() -> None:
    with pytest.raises(CompositionInfeasibleError):
        plan(native.Text("1234567", overflow=Never()).budget(min=2, prefer=4, stretch=2), target=TARGET)
    result = plan(native.Text("1234567", overflow=Truncate()).budget(min=2, prefer=4, stretch=2), target=TARGET)
    assert result.certificate is CertificateScope.FAMILY
    assert result.cost.get(Axis.DISPLAY_TEXT) == 6
    assert [event.message for event in result.report.events] == ["Shortening"]


def test_best_effort_budget_on_a_native_node_relaxes_only_the_reservation() -> None:
    target = components_v2_target(ADAPTER, limits=V2Limits(total_text=4))
    fits = native.Text("Fits", overflow=Never())
    with pytest.raises(CompositionInfeasibleError):
        plan(fits.budget(min=8, prefer=8), target=target)
    result = plan(fits.best_effort().budget(min=8, prefer=8), target=target, strict=True)
    assert result.certificate is CertificateScope.FAMILY
    assert result.cost.get(Axis.DISPLAY_TEXT) == 4
    assert not result.report.events


@pytest.mark.parametrize("unbreakable", [False, True])
def test_break_annotations_on_native_nodes_forbid_partial_groups(unbreakable: bool) -> None:
    first = native.Text("First", overflow=Never())
    second = native.Text("Second", overflow=Never())
    children = (sl.stack(first, second).unbreakable(),) if unbreakable else (first.keep_with_next(), second)
    node = sl.paginated(*children, key="r", title="R")
    result = plan(node, target=TARGET)
    assert result.certificate is CertificateScope.FAMILY
    identity = OccurrenceId(("root", "r"))
    with pytest.raises(LayoutInvariantError):
        plan(node, target=TARGET, composition=CompositionOptions(automatic=True, partitions={identity: (1, 2)}))


async def turn(event: sl.PageEvent) -> None:
    pytest.fail("planning invoked a page handler")


def test_controlled_native_pages_reuse_through_a_budget() -> None:
    session = PresentationState()

    def node(index: int) -> sl.adaptations.Budgeted[DiscordTarget]:
        text = native.Text("First\nSecond", overflow=Paginate(key="body", per=1, page=index, on_change=turn))
        return text.budget(min=0, prefer=100)

    first = plan(node(0), target=TARGET, session=session)
    session.apply_updates(first.session_updates)
    second = plan(node(1), target=TARGET, session=session)
    assert retained_allocation(second) is retained_allocation(first)
    assert "Second" in sl.scene.Codec.dumps(second.scene)


def test_classic_rejects_character_budgets_on_native_nodes() -> None:
    node = sl.paginated(native.Text("Body").budget(min=0, prefer=10), key="r", title="R")
    with pytest.raises(CompositionUnsupportedError):
        plan(node, target=classic_target(ADAPTER))
