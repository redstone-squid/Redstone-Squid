"""The runnable reference examples must be accepted by the real query parser."""

import pytest

from squid.bot.catalogue.search.help import BUILD_EXAMPLES, RECORD_EXAMPLES, _entry, _reference, baseline_search_hint
from squid.core.catalogue.domain.baseline import BaselineRestriction, TitleBaseline, display_baseline
from squid.core.search.application import SearchQueryParser
from squid.core.search.domain import SearchScope
from squid_i18n import source_text
from squid_ui.errors import UnsolvableLayoutError
from squid_ui.ext.discord import DISCORD_V2_DPY27
from squid_ui.ext.discord.rendering import render_static
from squid_ui.ext.discord.testing import payload_texts
from squid_ui.planning import CertificateScope, OccurrenceId, plan
from squid_ui.planning.composition import CapacityExceeded
from squid_ui.planning.resources import ResourceCost
from squid_ui.target_types import Axis


@pytest.mark.parametrize(
    ("scope", "query"),
    [(SearchScope.BUILDS, query) for _, query in BUILD_EXAMPLES]
    + [(SearchScope.RECORDS, query) for _, query in RECORD_EXAMPLES],
)
def test_help_examples_are_valid_queries(scope: SearchScope, query: str) -> None:
    assert SearchQueryParser(scope=scope).parse(query).expression is not None


def test_reference_entry_compacts_without_losing_its_label_or_description() -> None:
    entry = _reference((_entry("width", "Physical width in blocks."), _entry("height", "Height in blocks.")))
    normal = plan(entry, target=DISCORD_V2_DPY27)
    compact_target = DISCORD_V2_DPY27.reserve(ResourceCost({Axis.COMPONENTS: 39}))
    compact = plan(entry, target=compact_target, strict=True)

    assert normal.scene != compact.scene
    reference = OccurrenceId(("root", "reference"))
    assert dict(normal.report.selected_offers)[reference] == "fields"
    assert dict(compact.report.selected_offers)[reference] == "compact"
    assert compact.certificate is CertificateScope.FAMILY
    assert compact.report.search is not None
    assert any(
        isinstance(violation, CapacityExceeded) and violation.axis is Axis.COMPONENTS
        for violation in compact.report.search.violations
    )
    assert normal.certificate is CertificateScope.FAMILY
    view = render_static(entry, target=compact_target).view
    assert view is not None
    assert payload_texts(view) == ["width: Physical width in blocks.\n\nheight: Height in blocks."]
    assert not normal.report.events


def test_reference_entry_fails_when_neither_representation_fits() -> None:
    target = DISCORD_V2_DPY27.reserve(ResourceCost({Axis.COMPONENTS: 40}))
    with pytest.raises(UnsolvableLayoutError):
        plan(_reference((_entry("width", "Physical width in blocks."),)), target=target)


def test_title_search_help_uses_the_active_restriction() -> None:
    with display_baseline.set(None):
        assert baseline_search_hint() is None
    glass = BaselineRestriction(53, "No Glass", "Uses Glass", (), ("Door",))
    with display_baseline.set(TitleBaseline((glass,))):
        hint = baseline_search_hint()
        assert hint is not None
        message = source_text(hint, format="plain")
        assert "Uses Glass" in message
        assert 'NOT restriction:"No Glass"' in message
