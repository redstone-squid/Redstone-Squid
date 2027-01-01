from squid.core.builds.models import Door, Extender
from squid.core.records.application.restrictions import restriction_choice_groups, restriction_combinations
from squid.core.records.infrastructure.candidates import door_candidate, extender_candidate
from squid.core.tags.domain import RecordOperator
from squid.core.tags.models import (
    TagAssignment,
    TagAuthority,
    TagDefinition,
    TagModerationStatus,
    TagSemanticKind,
    TagValueType,
)


def test_seamless_extenders_also_qualify_for_flush_but_doors_do_not() -> None:
    definitions = {
        key: TagDefinition(
            id=i,
            stable_key=key,
            display_name=key.replace("_", " ").title(),
            authority=TagAuthority.OFFICIAL,
            semantic_kind=TagSemanticKind.RESTRICTION,
            restriction_type="wiring-placement",
            record_operator=RecordOperator.PRESENT,
            value_type=TagValueType.NONE,
            moderation_status=TagModerationStatus.APPROVED,
        )
        for i, key in enumerate(("full_seamless", "semi_seamless", "quart_seamless", "flush", "semi_flush"), 1)
    }
    door = Door(id=1, orientation="Door", door_width=2, door_height=2)
    extender = Extender(id=2, orientation="Upward", extension_length=3)
    for build in (door, extender):
        tag = TagAssignment(definitions["full_seamless"])
        tag.tag_id = 1
        build.tags.append(tag)
    extension = extender_candidate(extender, versions=frozenset(), definitions=definitions)
    assert extension is not None
    assert {t.stable_key for t in extension.restrictions} == {"full_seamless", "quart_seamless", "flush"}
    candidate = door_candidate(door, versions=frozenset(), expansion_tags=definitions)
    assert candidate is not None
    assert {t.stable_key for t in candidate.restrictions} == {"full_seamless", "semi_seamless", "quart_seamless"}
    assert all(
        len(tags) <= 1 for tags in restriction_combinations(restriction_choice_groups(candidate, {}), max_size=8)
    )
    door.orientation = "Skydoor"
    flush = TagAssignment(definitions["flush"])
    flush.tag_id = 4
    door.tags.append(flush)
    skydoor = door_candidate(door, versions=frozenset(), expansion_tags=definitions)
    assert skydoor is not None
    assert "semi_flush" not in {t.stable_key for t in skydoor.restrictions}
