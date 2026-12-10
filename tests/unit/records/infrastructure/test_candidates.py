import pytest

from squid.core.builds.domain.timing import TimingConvention
from squid.core.builds.models import Door, Extender
from squid.core.records.domain import TimingVariant
from squid.core.records.infrastructure.candidates import door_candidate, extender_candidate
from squid.core.tags.models import (
    TagAssignment,
    TagAuthority,
    TagDefinition,
    TagModerationStatus,
    TagSemanticKind,
    TagValueType,
)


def test_an_extender_competes_on_its_own_timings() -> None:
    extender = Extender(id=1, orientation="Upward", extension_length=3, extension_time=4, retraction_time=6)

    candidate = extender_candidate(extender, versions=frozenset(), bedrock=frozenset())

    assert candidate is not None
    assert candidate.candidate.timing_variants == (TimingVariant((6, 4, None, None)),)


@pytest.mark.parametrize(
    ("convention", "offset"),
    [(TimingConvention.OLDEST, 2), (TimingConvention.MID, -1), (TimingConvention.NEWEST, 0), (None, 0)],
)
def test_door_records_compare_in_newest_terms(convention: TimingConvention | None, offset: int) -> None:
    door = Door(
        id=1,
        orientation="Door",
        door_width=2,
        door_height=2,
        timing_convention=convention,
        normal_opening_time=12,
        visible_closing_time=20,
        closing_reset_time=-1,
    )
    source = door_candidate(door, versions=frozenset(), bedrock=frozenset())
    assert source.candidate.timing_variants == (TimingVariant((12 + offset, None, None, 20 + offset, None, -1)),)
    assert (door.normal_opening_time, door.visible_closing_time) == (12, 20)


@pytest.mark.parametrize(
    ("width", "depth", "volume", "minimum"), [(1, None, None, 7), (None, 1, None, None), (1, 2, 14, None)]
)
def test_physical_depth_is_independent_of_opening_depth(
    width: int | None, depth: int | None, volume: int | None, minimum: int | None
) -> None:
    door = Door(id=1, orientation="Door", door_width=3, door_height=3, width=width, height=7, depth=depth)
    extender = Extender(id=2, orientation="Upward", extension_length=3, width=width, height=7, depth=depth)
    source = door_candidate(door, versions=frozenset(), bedrock=frozenset())
    extension = extender_candidate(extender, versions=frozenset(), bedrock=frozenset())

    assert source.door_opening == (3, 3, 1)
    assert extension is not None
    for candidate in (source.candidate, extension.candidate):
        assert candidate.fixed_volume == volume
        assert candidate.minimum_volume == minimum


@pytest.mark.parametrize(
    ("dimensions", "dimensions_approximate", "reported_approximate", "record_volume"),
    [
        ((None, None, None), False, False, 96),
        ((None, None, None), False, True, None),
        ((4, 4, 5), False, False, None),
        ((4, 4, 5), True, False, 96),
        ((4, 4, 5), False, True, 80),
        ((4, 4, 5), True, True, None),
    ],
)
def test_record_volume_requires_a_comparable_exact_measurement(
    dimensions: tuple[int | None, int | None, int | None],
    dimensions_approximate: bool,
    reported_approximate: bool,
    record_volume: int | None,
) -> None:
    door = Door(
        id=1,
        orientation="Door",
        door_width=2,
        door_height=2,
        dimensions_approximate=dimensions_approximate,
        reported_volume=96,
        reported_volume_approximate=reported_approximate,
        normal_opening_time=8,
        normal_opening_time_approximate=True,
        normal_closing_time=12,
    )
    door.dimensions = dimensions

    source = door_candidate(door, versions=frozenset(), bedrock=frozenset())

    assert source.candidate.fixed_volume == record_volume
    assert source.candidate.timing_variants == (TimingVariant((None, None, 12, None, None, None)),)


def test_server_name_does_not_qualify_a_build_for_an_edition() -> None:
    door = Door(id=1, orientation="Door", door_width=2, door_height=2, version_spec="server:bedrock-lab:Java 1.21")
    assert door_candidate(door, versions=frozenset(), bedrock=frozenset()).editions == {"Java"}


def test_expansion_subtype_implies_generic_restriction_without_using_sample_volume() -> None:
    def definition(id_: int, key: str, name: str) -> TagDefinition:
        return TagDefinition(
            id=id_,
            stable_key=key,
            display_name=name,
            authority=TagAuthority.OFFICIAL,
            semantic_kind=TagSemanticKind.RESTRICTION,
            restriction_type="wiring-placement",
            value_type=TagValueType.NONE,
            moderation_status=TagModerationStatus.APPROVED,
        )

    generic = definition(1, "expandable", "Expandable")
    subtype = definition(2, "infinitely_expandable", "Infinitely Expandable")
    assignment = TagAssignment(subtype)
    assignment.tag_id = subtype.id
    door = Door(id=10, door_width=4, door_height=4, orientation="Door", width=6, height=6, depth=2)
    door.tags.append(assignment)

    candidate = door_candidate(door, versions=frozenset(), bedrock=frozenset(), expansion_tags={"expandable": generic})
    assert {tag.stable_key for tag in candidate.restrictions} == {"expandable", "infinitely_expandable"}
    assert candidate.candidate.fixed_volume is None
