from squid.core.builds.domain.models import BuildStatus
from squid.core.builds.domain.tags import UnresolvedTags
from squid.core.builds.domain.titles import format_build_category
from squid.core.builds.models import BuildUnresolvedTag, Door, Utility
from squid.core.catalogue.domain.baseline import (
    BaselinePreferences,
    BaselineRestriction,
    TitleBaseline,
    display_baseline,
)
from squid.core.catalogue.domain.titles import CatalogueName, FormalHeading, RulesTitleFormatter
from squid.core.i18n import localization_for
from squid.core.records.domain.categories import CategoryIdentity, DoorShape
from squid.core.records.domain.models import MaterializationSource
from squid.core.records.models import RecordDefinition
from squid_i18n import localization_scope
from tests.support.tags import assign_tags, official_tag

SLIMELESS = BaselineRestriction(21, "No Slime Blocks", "Slime Blocks", ("Slimeless",), ("Door",))
NO_SLIME = official_tag("No Slime Blocks", "component", id=21, translations={"zh-CN": "无黏液块"})
NO_OBSERVERS = official_tag("No Observers", "component", translations={"zh-CN": "无侦测器"})


def test_viewer_can_override_or_disable_the_catalogue_default() -> None:
    assert BaselinePreferences((SLIMELESS,), None, (21,)).effective == TitleBaseline((SLIMELESS,))
    assert BaselinePreferences((SLIMELESS,), (), (21,)).effective is None
    assert BaselinePreferences((SLIMELESS,), (21,), ()).effective == TitleBaseline((SLIMELESS,))


def test_baseline_uses_build_restrictions_and_keeps_index_wording_canonical() -> None:
    door = Door(door_width=3, door_height=3, orientation="Door", submission_status=BuildStatus.APPROVED)
    with display_baseline.set(TitleBaseline((SLIMELESS,))):
        assert door.catalogue_name.inline == "3x3 Door"
        assign_tags(door, NO_SLIME, NO_OBSERVERS)
        assert door.catalogue_name.inline == "No Observers 3x3 Door"
        assert "No Slime Blocks" in format_build_category(door).catalogue_name.inline
        assert Utility().catalogue_name.inline == "Utility"


def test_record_baseline_uses_the_category_and_preserves_the_criterion() -> None:
    open_category = CategoryIdentity(DoorShape("3x3", "Door"), ())
    slimeless_category = CategoryIdentity(DoorShape("3x3", "Door"), (21,))
    general = CatalogueName(FormalHeading("Fastest 3x3 Door", None), "Fastest 3x3 Door")
    restricted = CatalogueName(FormalHeading("Fastest 3x3 Door", "No Slime Blocks"), "Fastest No Slime Blocks 3x3 Door")
    with display_baseline.set(TitleBaseline((SLIMELESS,))):
        assert open_category.display_name(general).inline == "Fastest 3x3 Door (incl. Slime Blocks)"
        assert slimeless_category.display_name(restricted) == general
        wiring = CatalogueName(
            FormalHeading("3x3 Door", "Only Wiring Slime Blocks"), "Only Wiring Slime Blocks 3x3 Door"
        )
        assert open_category.display_name(wiring) == wiring


def test_multiple_assumptions_follow_catalogue_order_and_ignore_retired_ids() -> None:
    glass = BaselineRestriction(53, "No Glass", "Glass", (), ("Door",))
    prefs = BaselinePreferences((glass, SLIMELESS), (999, 21, 53), ())
    title = CatalogueName(FormalHeading("Fastest 3x3 Door", None), "Fastest 3x3 Door")
    with display_baseline.set(prefs.effective):
        open_category = CategoryIdentity(DoorShape("3x3", "Door"), ())
        assert open_category.display_name(title).inline == "Fastest 3x3 Door (incl. Glass, Slime Blocks)"
        door = Door(door_width=3, door_height=3, orientation="Door", submission_status=BuildStatus.APPROVED)
        assign_tags(door, NO_SLIME, official_tag("No Glass", "component", id=53))
        assert "No Glass" in format_build_category(door).catalogue_name.inline
        assert door.catalogue_name.inline == "3x3 Door"


def test_chinese_titles_survive_record_storage_and_viewer_preferences() -> None:
    door = Door(
        door_width=3,
        door_height=3,
        orientation="Door",
        submission_status=BuildStatus.APPROVED,
        unresolved_tags=BuildUnresolvedTag.from_names(
            UnresolvedTags(restrictions=(("miscellaneous_restrictions", "Workshop A"),))
        ),
    )
    assign_tags(door, NO_SLIME, NO_OBSERVERS)
    title = RulesTitleFormatter().format_record("smallest", format_build_category(door))
    english = title.catalogue_name
    definition = RecordDefinition(
        record_id=1,
        rules_revision_id=1,
        materialization_source=MaterializationSource.EAGER,
        first_line=english.formal.first_line,
        inline_name=english.inline,
        second_line=english.formal.second_line,
        title_parts=title.parts(),
    )
    with localization_scope(localization_for("zh-CN")):
        assert door.catalogue_name.formal.first_line == "3x3门"
        assert definition.catalogue_name.inline.startswith("最小")
        subtitle = definition.catalogue_name.formal.second_line
        assert subtitle is not None
        assert subtitle.endswith("Workshop A")
        assert definition.source_name == english
        with display_baseline.set(TitleBaseline((SLIMELESS,))):
            category = CategoryIdentity(DoorShape("3x3", "Door"), (21,))
            assert definition.name_for_category(category, "smallest", omit_criterion=True) == door.catalogue_name
            assert door.catalogue_name.inline == "无侦测器3x3门（Workshop A）"  # noqa: RUF001
            door.tags = []
            door.component_restrictions = []
            assert door.catalogue_name.inline == "3x3门（Workshop A）"  # noqa: RUF001
    assert definition.catalogue_name == english
