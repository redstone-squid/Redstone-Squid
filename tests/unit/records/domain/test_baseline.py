from squid.core.builds.domain.models import BuildStatus
from squid.core.builds.domain.titles import format_build_category
from squid.core.builds.models import DoorBuild, UtilityBuild
from squid.core.catalogue.domain.baseline import BaselinePreferences, BaselineRestriction, display_baseline
from squid.core.catalogue.domain.titles import CatalogueName, FormalHeading
from squid.core.records.application.models import CategoryIdentity
from squid.core.records.domain import BuildKind

SLIMELESS = BaselineRestriction(21, "No Slime Blocks", "Slimeful", ("Slimeless",), ("Door",))


def test_viewer_can_override_or_disable_the_catalogue_default() -> None:
    assert BaselinePreferences((SLIMELESS,), None, 21).effective == SLIMELESS
    assert BaselinePreferences((SLIMELESS,), 0, 21).effective is None
    assert BaselinePreferences((SLIMELESS,), 21, 0).effective == SLIMELESS


def test_baseline_uses_build_restrictions_and_keeps_index_wording_canonical() -> None:
    door = DoorBuild(door_width=3, door_height=3, orientation="Door", submission_status=BuildStatus.APPROVED)
    with display_baseline.set(SLIMELESS):
        assert door.catalogue_name.inline == "Slimeful 3x3 Door"
        door.component_restrictions = ["No Slime Blocks", "No Observers"]
        assert door.catalogue_name.inline == "No Observers 3x3 Door"
        assert "No Slime Blocks" in format_build_category(door).catalogue_name.inline
        assert UtilityBuild().catalogue_name.inline == "Utility"


def test_record_baseline_uses_the_category_and_preserves_the_criterion() -> None:
    open_category = CategoryIdentity(BuildKind.DOOR, "3x3", ())
    slimeless_category = CategoryIdentity(BuildKind.DOOR, "3x3", (21,))
    general = CatalogueName(FormalHeading("Fastest 3x3 Door", None), "Fastest 3x3 Door")
    restricted = CatalogueName(FormalHeading("Fastest 3x3 Door", "No Slime Blocks"), "Fastest No Slime Blocks 3x3 Door")
    with display_baseline.set(SLIMELESS):
        assert open_category.display_name(general, "fastest").inline == "Fastest Slimeful 3x3 Door"
        assert slimeless_category.display_name(restricted, "fastest") == general
