import pytest

from squid.core.catalogue.domain import (
    DoorCategory,
    ExtenderCategory,
    RulesTitleFormatter,
    TitleDiagnosticCode,
    TitleSection,
    TitleTag,
    TrapdoorPlacement,
)
from squid.core.records.domain.models import RecordCriterion


def test_formats_door_title_in_rules_order() -> None:
    formatter = RulesTitleFormatter()

    category = formatter.format_door(
        DoorCategory(
            tags=(
                TitleTag("wiring-placement", "seamless", 1, 1),
                TitleTag("wiring-placement", "flush", 2, 2),
                TitleTag("pattern", "iris", 3, 1),
                TitleTag("pattern", "funnel", 4, 2),
                TitleTag("component", "observerless", 5, 1),
            ),
            wiring_restrictions=("flush", "seamless"),
            animated_restrictions=("full-sync",),
            size="5x5",
            types=("iris", "funnel"),
            orientation="trapdoor",
            component_restrictions=("no slimes", "observerless"),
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
            types=("Regular",),
            orientation="door",
        )
    )

    record = formatter.format_record(RecordCriterion.SMALLEST, category)

    assert record.catalogue_name.formal.first_line == "Smallest 2x2 door"
    assert record.catalogue_name.formal.second_line is None


def test_extender_category_rejects_non_positive_length() -> None:
    with pytest.raises(ValueError, match="positive"):
        ExtenderCategory(wiring_restrictions=(), orientation="upward", length=0, types=("regular",))


def test_preserves_display_case_deduplicates_and_orders_unknown_terms_last() -> None:
    category = RulesTitleFormatter().format_door(
        DoorCategory(
            tags=(
                TitleTag("wiring-placement", "flush", 1, 1),
                TitleTag("pattern", "iris", 2, 1),
            ),
            wiring_restrictions=("Unlisted Zebra", "FLUSH", "unlisted alpha", "flush"),
            animated_restrictions=(),
            size="3x3",
            types=("Regular", "Mystery", "IRIS"),
            orientation="DOOR",
        )
    )

    assert category.catalogue_name.formal.first_line == "FLUSH unlisted alpha Unlisted Zebra 3x3 IRIS Mystery DOOR"
    assert category.title_tokens[0].source_value == "FLUSH"
    assert category.title_tokens[1].recognized is False
    assert {diagnostic.code for diagnostic in category.diagnostics} == {
        TitleDiagnosticCode.DUPLICATE_TERM,
        TitleDiagnosticCode.UNKNOWN_TERM,
    }


def test_prefers_non_alias_term_without_changing_stored_spelling() -> None:
    category = RulesTitleFormatter().format_door(
        DoorCategory(
            wiring_restrictions=(),
            animated_restrictions=(),
            size="4x4",
            types=("VAULT", "Dual Funnel"),
            orientation="Door",
        )
    )

    assert category.catalogue_name.formal.first_line == "4x4 Dual Funnel Door"
    diagnostic = next(item for item in category.diagnostics if item.code is TitleDiagnosticCode.DUPLICATE_ALIAS)
    assert diagnostic.as_dict()["terms"] == ["VAULT", "Dual Funnel"]


def test_explicit_trapdoor_placement_rewrites_orientation_and_suppresses_restriction() -> None:
    category = RulesTitleFormatter().format_door(
        DoorCategory(
            tags=(
                TitleTag("wiring-placement", "full trapdoor", 1, 1),
                TitleTag("wiring-placement", "flush", 2, None),
            ),
            wiring_restrictions=("Full Trapdoor", "Flush"),
            animated_restrictions=(),
            size="2x2",
            types=("Regular",),
            orientation="Skydoor",
            trapdoor_placement=TrapdoorPlacement.FLOOR,
        )
    )

    assert category.catalogue_name.formal.first_line == "Flush 2x2 Floor Trapdoor"
    assert not category.diagnostics


def test_ambiguous_trapdoor_is_retained_with_diagnostic() -> None:
    category = RulesTitleFormatter().format_door(
        DoorCategory(
            wiring_restrictions=("Trapdoor",),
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
            tags=(TitleTag("component", "no observers", 1, 1),),
            component_restrictions=("No Observers", "Custom Component"),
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
            tags=(
                TitleTag("wiring-placement", "full tileable", 1, 1),
                TitleTag("wiring-placement", "weatherproof", 2, 2),
                TitleTag("animated", "super sync", 3, 1),
                TitleTag("animated", "clean", 4, 2),
                TitleTag("animated", "scissor", 5, 3),
            ),
            wiring_restrictions=("Weatherproof", "3 Wide", "Full Tileable"),
            animated_restrictions=("Scissor", "Clean", "Super Sync"),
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
        ("Full Floor Hipster", "Door", "Flush 3x3 Hipster"),
        ("Semi Floor Hipster", "Door*", "Flush 3x3 Semi Hipster"),
        ("Full Ceiling Hipster", "Door", "Full Ceiling Hipster Flush 3x3 Door"),
        ("Full Floor Hipster", "Skydoor", "Full Floor Hipster Flush 3x3 Skydoor"),
    ],
)
def test_floor_hipster_replaces_door_orientation(restriction: str, orientation: str, expected: str) -> None:
    category = RulesTitleFormatter().format_door(
        DoorCategory(
            tags=(TitleTag("wiring-placement", restriction, 1, 1), TitleTag("wiring-placement", "Flush", 2, 2)),
            wiring_restrictions=(restriction, "Flush"),
            animated_restrictions=(),
            size="3x3",
            types=(),
            orientation=orientation,
        )
    )

    assert category.catalogue_name.formal.first_line == expected
