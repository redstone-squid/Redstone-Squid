from squid.core.catalogue.domain import (
    DoorCategory,
    ExtenderCategory,
    RulesTitleFormatter,
    TitleSection,
    TitleTag,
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
    assert category.catalogue_name.formal.second_line == "observerless, no slimes, directional"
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
