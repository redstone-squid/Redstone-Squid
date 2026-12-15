"""Fixed item groups specify boundaries, without bypassing target certification."""

import pytest

import squid_ui as ui
import squid_ui.ext.html as html
from squid_ui.ext.discord import testing as discord_testing
from squid_ui.planning import CompositionInfeasibleError, plan
from squid_ui.planning.composition import CertificateScope
from tests.support.planning import retained_allocation


def test_fixed_groups_preserve_membership_and_short_final_group() -> None:
    document = ui.bullets(*(ui.bullet(str(i), key=str(i)) for i in range(5)), key="results", group_size=2)
    assert document.group_count == 3
    result = plan(document, target=html.target())
    assert result.certificate is CertificateScope.FAMILY
    region = next(iter(retained_allocation(result).regions.values()))
    assert region.cuts == (2, 4, 5)
    assert [len(anchors) for anchors in region.anchors] == [2, 2, 1]


def test_fixed_groups_fail_when_the_group_cannot_fit() -> None:
    target = discord_testing.target_profile("groups")
    entries = (ui.bullet("a" * 2100, key="first"), ui.bullet("b" * 2100, key="second"))
    fixed = ui.bullets(*entries, key="results", group_size=2)
    assert fixed.group_count == 1
    with pytest.raises(CompositionInfeasibleError):
        plan(fixed, target=target)
    adaptive = plan(ui.bullets(*entries, key="results", page_size=2), target=target)
    assert adaptive.certificate is CertificateScope.FAMILY
    assert len(next(iter(retained_allocation(adaptive).regions.values())).cuts) > 1
    assert fixed.group_count == 1


def test_fixed_groups_validate_the_count_policy() -> None:
    with pytest.raises(ValueError, match="choose group_size"):
        ui.bullets("one", key="results", group_size=2, page_size=2)
    with pytest.raises(ValueError, match="group_size must be positive"):
        ui.bullets("one", key="results", group_size=0)
    assert ui.bullets(key="empty", group_size=2).group_count == 0
