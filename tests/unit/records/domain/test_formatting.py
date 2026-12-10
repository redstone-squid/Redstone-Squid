import pytest

from squid.core.catalogue.domain import (
    CatalogueName,
    DoorCategory,
    ExtenderCategory,
    FormalHeading,
    RulesTitleFormatter,
    TitleDiagnosticCode,
    TitleSection,
    TitleTag,
    TitleTerm,
    TrapdoorPlacement,
)
from squid.core.records.domain.models import RecordCriterion


def test_formats_door_title_in_rules_order() -> None:
    formatter = RulesTitleFormatter()

    category = formatter.format_door(
        DoorCategory(
            wiring_restrictions=(TitleTag("flush", 2, "flush", 2), TitleTag("seamless", 1, "seamless", 1)),
            animated_restrictions=("full-sync",),
            size="5x5",
            types=(TitleTag("iris", 3, "iris", 1), TitleTag("funnel", 4, "funnel", 2)),
            orientation="trapdoor",
            component_restrictions=("no slimes", TitleTag("observerless", 5, "observerless", 1)),
            miscellaneous_restrictions=("directional",),
        )
    )

    assert category.catalogue_name.formal.first_line == "seamless flush full-sync 5x5 iris funnel trapdoor"
    assert category.catalogue_name.formal.second_line == "observerless no slimes directional"
    assert formatter.format_record("smallest", category).catalogue_name.inline == (
        "Smallest observerless no slimes seamless flush full-sync 5x5 iris funnel trapdoor (directional)"
    )
    assert [token.section for token in category.title_tokens] == [
        TitleSection.WIRING,
        TitleSection.WIRING,
        TitleSection.ANIMATED,
        TitleSection.SIZE,
        TitleSection.TYPE,
        TitleSection.TYPE,
        TitleSection.ORIENTATION,
    ]


def test_formats_extender_title_in_rules_order() -> None:
    formatter = RulesTitleFormatter()

    category = formatter.format_extender(
        ExtenderCategory(
            wiring_restrictions=("seamless",),
            orientation="upward",
            length=3,
            types=("glass",),
            component_restrictions=("slimeless",),
        )
    )

    assert category.catalogue_name.formal.first_line == "seamless upward 3 glass Piston Extender"
    assert category.catalogue_name.formal.second_line == "slimeless"


def test_formats_base_title_before_category() -> None:
    formatter = RulesTitleFormatter()
    category = formatter.format_door(
        DoorCategory(
            wiring_restrictions=(),
            animated_restrictions=(),
            size="2x2",
            types=(TitleTag("Regular", 1, "regular", 1),),
            orientation="door",
        )
    )

    record = formatter.format_record(RecordCriterion.SMALLEST, category)

    assert record.catalogue_name.formal.first_line == "Smallest 2x2 door"
    assert record.catalogue_name.formal.second_line is None


def test_extender_category_rejects_non_positive_length() -> None:
    with pytest.raises(ValueError, match="positive"):
        ExtenderCategory(wiring_restrictions=(), orientation="upward", length=0, types=())


def test_preserves_display_case_deduplicates_and_orders_unknown_terms_last() -> None:
    category = RulesTitleFormatter().format_door(
        DoorCategory(
            wiring_restrictions=("Unlisted Zebra", TitleTag("FLUSH", 1, "flush", 1), "unlisted alpha", "flush"),
            animated_restrictions=(),
            size="3x3",
            types=(TitleTag("Regular", 3, "regular", 1), "Mystery", TitleTag("IRIS", 2, "iris", 1)),
            orientation="DOOR",
        )
    )

    assert category.catalogue_name.formal.first_line == "FLUSH unlisted alpha Unlisted Zebra 3x3 IRIS Mystery DOOR"
    assert category.title_tokens[0].tag_key == "flush"
    assert category.title_tokens[1].recognized is False
    assert {diagnostic.code for diagnostic in category.diagnostics} == {
        TitleDiagnosticCode.DUPLICATE_TERM,
        TitleDiagnosticCode.UNKNOWN_TERM,
    }


def test_regular_is_recognized_by_key_not_name() -> None:
    category = RulesTitleFormatter().format_door(
        DoorCategory(
            wiring_restrictions=(),
            animated_restrictions=(),
            size="4x4",
            types=(TitleTag("Standard", 1, "regular", 1), "Regular"),
            orientation="Door",
        )
    )

    assert category.catalogue_name.formal.first_line == "4x4 Regular Door"


def test_explicit_trapdoor_placement_rewrites_orientation_and_suppresses_restriction() -> None:
    category = RulesTitleFormatter().format_door(
        DoorCategory(
            wiring_restrictions=(TitleTag("Full Trapdoor", 1, "full_trapdoor", 1), TitleTag("Flush", 2, "flush")),
            animated_restrictions=(),
            size="2x2",
            types=(),
            orientation="Skydoor",
            trapdoor_placement=TrapdoorPlacement.FLOOR,
        )
    )

    assert category.catalogue_name.formal.first_line == "Flush 2x2 Floor Trapdoor"
    assert not category.diagnostics


def test_ambiguous_trapdoor_is_retained_with_diagnostic() -> None:
    category = RulesTitleFormatter().format_door(
        DoorCategory(
            wiring_restrictions=(TitleTag("Trapdoor", 1, "trapdoor"),),
            animated_restrictions=(),
            size="2x2",
            types=(),
            orientation="Skydoor",
        )
    )

    assert category.catalogue_name.formal.first_line == "Trapdoor 2x2 Skydoor"
    assert category.diagnostics[-1].code is TitleDiagnosticCode.AMBIGUOUS_TRAPDOOR


def test_unknown_subtitle_terms_keep_section_origin() -> None:
    category = RulesTitleFormatter().format_extender(
        ExtenderCategory(
            wiring_restrictions=(),
            orientation="Horizontal",
            length=2,
            types=(),
            component_restrictions=(TitleTag("No Observers", 1, "no_observers", 1), "Custom Component"),
            miscellaneous_restrictions=("Up-To-Date",),
        )
    )

    assert category.catalogue_name.formal.second_line == "No Observers Custom Component Up-To-Date"
    assert category.subtitle_tokens[1] == category.subtitle_tokens[1].__class__(
        value="Custom Component",
        section=TitleSection.COMPONENT,
        recognized=False,
        source_value="Custom Component",
    )


def test_recognizes_rules_animated_and_dynamic_wiring_terms() -> None:
    category = RulesTitleFormatter().format_door(
        DoorCategory(
            wiring_restrictions=(
                TitleTag("Weatherproof", 2, "weatherproof", 2),
                "3 Wide",
                TitleTag("Full Tileable", 1, "full_tileable", 1),
            ),
            animated_restrictions=(
                TitleTag("Scissor", 5, "scissor", 3),
                TitleTag("Clean", 4, "clean", 2),
                TitleTag("Super Sync", 3, "super_sync", 1),
            ),
            size="3 Wide",
            types=(),
            orientation="Trapdoor",
        )
    )

    assert all(token.recognized for token in category.title_tokens)
    assert (
        category.catalogue_name.formal.first_line
        == "Full Tileable Weatherproof 3 Wide Super Sync Clean Scissor 3 Wide Trapdoor"
    )


@pytest.mark.parametrize(
    ("restriction", "orientation", "expected"),
    [
        (TitleTag("Full Floor Hipster", 1, "full_floor_hipster", 1), "Door", "Flush 3x3 Hipster"),
        (TitleTag("Semi Floor Hipster", 1, "semi_floor_hipster", 1), "Door*", "Flush 3x3 Semi Hipster"),
        (TitleTag("Floor Hip", 1, "full_floor_hipster", 1), "Door", "Flush 3x3 Hipster"),
        (TitleTag("Full Ceiling Hipster", 1, "full_ceiling_hipster", 1), "Door", "Full Ceiling Hipster Flush 3x3 Door"),
        (TitleTag("Full Floor Hipster", 1, "full_floor_hipster", 1), "Skydoor", "Full Floor Hipster Flush 3x3 Skydoor"),
        ("Full Floor Hipster", "Door", "Flush Full Floor Hipster 3x3 Door"),
    ],
)
def test_floor_hipster_replaces_door_orientation(restriction: TitleTerm, orientation: str, expected: str) -> None:
    category = RulesTitleFormatter().format_door(
        DoorCategory(
            wiring_restrictions=(restriction, TitleTag("Flush", 2, "flush", 2)),
            animated_restrictions=(),
            size="3x3",
            types=(),
            orientation=orientation,
        )
    )

    assert category.catalogue_name.formal.first_line == expected


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("Thunderdoor", "Thunderdoor"),
        ("  Piston\n door v2 ", "Piston door v2"),
        ("3x3 piston door", None),
        ("Flush door", None),
        ("   ", None),
        (None, None),
    ],
)
def test_given_name_is_kept_only_when_it_adds_words(given: str | None, expected: str | None) -> None:
    name = CatalogueName(FormalHeading("3x3 Flush Piston Door", None), "3x3 Flush Piston Door")

    assert name.distinct(given) == expected
