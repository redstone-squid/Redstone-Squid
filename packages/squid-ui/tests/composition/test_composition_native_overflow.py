"""Native text permissions expose their losses to the shared planner."""

from typing import Any

import pytest

import squid_ui as sl
from squid_ui import scene
from squid_ui.ext.discord.limits import ClassicLimits, V2Limits
from squid_ui.ext.discord.planning.discord import classic_target, components_v2_target
from squid_ui.ext.discord.primitives import nodes as native
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.planning import plan
from squid_ui.planning.adapter import AdapterProfile
from squid_ui.planning.composition import CertificateScope
from squid_ui.planning.composition_search import CompositionInfeasibleError
from squid_ui.planning.target import Target

ADAPTER = AdapterProfile(DiscordAdapter, "native-overflow.discord", "1")
TARGETS: list[Target[Any, Any, Any, Any]] = [
    components_v2_target(ADAPTER, limits=V2Limits(total_text=10)),
    classic_target(ADAPTER, limits=ClassicLimits(content=10)),
]


@pytest.mark.parametrize("target", TARGETS, ids=lambda target: target.id)
def test_truncated_text_in_a_region_shortens_prose(target: Target[Any, Any, Any, Any]) -> None:
    node = sl.paginated(native.Text("abcdefghijk").truncate(), key="r", title="R")
    result = plan(node, target=target)
    assert result.certificate is CertificateScope.FAMILY
    assert "abcdefghi…" in scene.Codec.dumps(result.scene)
    assert [event.message for event in result.report.events] == ["Shortening"]
    with pytest.raises(CompositionInfeasibleError):
        plan(node, target=target, strict=True)


@pytest.mark.parametrize("target", TARGETS, ids=lambda target: target.id)
def test_native_text_fallbacks_retain_the_preferred_fitting_rung(target: Target[Any, Any, Any, Any]) -> None:
    node = sl.fallback(native.Text("Too long to fit here"), native.Text("First rung"), native.Text("Second"))
    result = plan(sl.paginated(node, key="r", title="R"), target=target)
    assert result.certificate is CertificateScope.FAMILY
    assert "First rung" in scene.Codec.dumps(result.scene)
    assert [event.message for event in result.report.events] == ["Replacement"]
    with pytest.raises(CompositionInfeasibleError):
        plan(sl.paginated(node, key="r", title="R"), target=target, strict=True)


@pytest.mark.parametrize("target", TARGETS, ids=lambda target: target.id)
def test_a_truncated_last_fallback_shortens(target: Target[Any, Any, Any, Any]) -> None:
    node = sl.fallback(native.Text("The preferred content is long"), native.Text("Another long replacement").truncate())
    result = plan(sl.paginated(node, key="r", title="R"), target=target)
    assert "Another l…" in scene.Codec.dumps(result.scene)
    assert {event.message for event in result.report.events} == {"Replacement", "Shortening"}


@pytest.mark.parametrize("target", TARGETS, ids=lambda target: target.id)
def test_fitting_primary_is_lossless_even_with_native_fallbacks(target: Target[Any, Any, Any, Any]) -> None:
    node = sl.fallback(native.Text("Preferred"), native.Text("Compact"))
    result = plan(sl.paginated(node, key="r", title="R"), target=target, strict=True)
    assert "Preferred" in scene.Codec.dumps(result.scene)
    assert not result.report.events


@pytest.mark.parametrize("target", TARGETS, ids=lambda target: target.id)
def test_native_drop_removes_whole_text_and_preserves_other_content(target: Target[Any, Any, Any, Any]) -> None:
    node = sl.paginated(native.Heading("Too long to fit").optional(), native.Text("Kept"), key="r", title="R")
    result = plan(node, target=target)
    wire = scene.Codec.dumps(result.scene)
    assert "Kept" in wire and "Too long" not in wire and "## " not in wire
    assert [event.message for event in result.report.events] == ["Omission"]
    with pytest.raises(CompositionInfeasibleError):
        plan(node, target=target, strict=True)
