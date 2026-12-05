import pytest

from squid.core.builds.domain.expandable_size import ExpandableSize
from squid.core.builds.domain.expansion import DoorParameterization, ExpansionBranch, ExpansionParameter
from squid.core.builds.domain.titles import format_build_category
from squid.core.builds.models import Door
from squid.core.catalogue.domain.titles import DoorCategory, FormattedTitle, RulesTitleFormatter, TitleTag
from squid.core.tags.domain.keys import EXPANDABLE


@pytest.mark.parametrize(
    ("width", "height", "domain", "title"),
    [
        ("n", "4", None, "4 high Expandable Door"),
        ("4", "n", None, "4 wide Expandable Door"),
        ("2n", "2n", None, "2n \N{MULTIPLICATION SIGN} 2n Expandable Door"),
        ("n+1", "n", None, "(n+1) \N{MULTIPLICATION SIGN} n Expandable Door"),
        ("n", "n", "n % 2 = 0", "n \N{MULTIPLICATION SIGN} n Expandable Door (n even)"),
    ],
)
def test_build_title_uses_opening_formulas(width: str, height: str, domain: str | None, title: str) -> None:
    build = Door(
        door_width=4,
        door_height=4,
        orientation="Door",
        parameterization=DoorParameterization(
            parameters=(ExpansionParameter(name="n"),),
            branches=(ExpansionBranch(opening_width=width, opening_height=height, domain=domain),),
        ),
    )
    formatted = format_build_category(build)
    assert FormattedTitle.from_parts(formatted.parts()).catalogue_name.inline == title


def test_branches_with_different_openings_point_to_the_details() -> None:
    build = Door(
        orientation="Door",
        parameterization=DoorParameterization(
            parameters=(ExpansionParameter(name="n"),),
            branches=(
                ExpansionBranch(opening_width="n", opening_height="n"),
                ExpansionBranch(opening_width="n", opening_height="n+1"),
            ),
        ),
    )
    assert build.catalogue_name.inline == "Expandable Door (see opening formulas)"


def test_record_title_groups_expansion_with_miscellaneous_eligibility() -> None:
    formatter = RulesTitleFormatter()
    category = formatter.format_door(
        DoorCategory(
            (TitleTag("Expandable", 1, EXPANDABLE),),
            (),
            "4x4",
            (),
            "Door",
            miscellaneous_restrictions=(TitleTag("Not Locational", 2, "not_locational"),),
            record_opening=True,
        )
    )
    title = formatter.format_record("smallest", category)
    assert title.catalogue_name.inline == "Smallest 4x4 Door (Expandable; Not Locational)"
    assert title.catalogue_name.formal.second_line == "(Expandable; Not Locational)"


def test_unbounded_single_axis_can_be_named_from_the_size_editor() -> None:
    build = Door(
        door_height=4,
        orientation="Door",
        parameterization=ExpandableSize(axis="width", minimum=1, maximum_kind="unbounded").to_expansion(),
    )
    assert build.catalogue_name.inline == "4 high Infinitely Expandable Door"


@pytest.mark.parametrize(
    ("domain", "title"),
    [(None, "4 high Infinitely Expandable Door"), ("n <= 8", "4 high Expandable Door")],
)
def test_infinite_title_depends_on_opening_domain(domain: str | None, title: str) -> None:
    build = Door(
        orientation="Door",
        parameterization=DoorParameterization(
            parameters=(
                ExpansionParameter(
                    name="n", minimum=0, maximum_kind="unbounded", initial_steps=(), repeating_steps=(1,)
                ),
            ),
            branches=(ExpansionBranch(opening_width="n", opening_height="4", domain=domain),),
        ),
    )
    assert build.catalogue_name.inline == title
