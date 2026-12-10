import pytest

from squid.bot.catalogue.build_label import build_label, build_subtitle
from squid.core.builds.models import Door


@pytest.mark.parametrize(("given", "leads"), [("Thunderbolt", True), ("3x3 door", False), (None, False)])
def test_a_distinct_creator_name_leads_and_the_catalogue_name_follows(given: str | None, leads: bool) -> None:
    build = Door(id=7, door_width=3, door_height=3, display_name=given)
    catalogue = build.catalogue_name.inline

    assert build_label(build).resolve() == (given if leads else catalogue)
    subtitle = build_subtitle(build)
    assert (subtitle and subtitle.resolve()) == (catalogue if leads else None)
