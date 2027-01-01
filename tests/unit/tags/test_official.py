"""Git's official tag declarations must be consistent before anything syncs them."""

from dataclasses import replace
from pathlib import Path

import pytest

from squid.core.tags.domain import TagSemanticKind
from squid.core.tags.domain.official import Expansion, OfficialTag, OfficialTags, Trait
from squid.core.tags.official import OFFICIAL_TAGS


def test_declarations_load() -> None:
    assert {OFFICIAL_TAGS.expansion(kind).key for kind in Expansion} == OFFICIAL_TAGS.expansion_keys


def test_glossary_definitions_link_to_their_rules_sections() -> None:
    rules = (Path(__file__).resolve().parents[3] / "docs/door-rules.md").read_text()
    for tag in OFFICIAL_TAGS:
        if tag.kind is not TagSemanticKind.RESTRICTION:
            assert tag.description
        assert (tag.group is not None) == (tag.kind is TagSemanticKind.PATTERN)
        if tag.kind is not TagSemanticKind.SHOWCASE:
            # Only a restriction that the door rules don't define may go without a link.
            assert tag.rules_anchor is not None or not tag.has_records("door")
        if tag.rules_anchor is not None:
            section = tag.rules_anchor.removeprefix("/rules#")
            assert "{#" + section + "}" in rules


def _tag(key: str, **changes: object) -> OfficialTag:
    return replace(OfficialTag(key=key, name=key.title(), kind=TagSemanticKind.PATTERN), **changes)  # type: ignore[arg-type]


_REQUIRED = [
    *(_tag(kind.value, expansion=kind) for kind in Expansion),
    _tag("trapdoor", traits=frozenset({Trait.TRAPDOOR})),
]


@pytest.mark.parametrize(
    ("tags", "problem"),
    [
        ([*_REQUIRED, _tag("a"), _tag("a", name="Renamed")], "Duplicate official tag key"),
        ([*_REQUIRED, _tag("a", name="Same"), _tag("b", name="same")], "share a name"),
        ([*_REQUIRED, _tag("a", is_a=("missing",))], "unknown tag"),
        ([*_REQUIRED, _tag("a"), _tag("b", is_a=("a",))], "share a family"),
        ([*_REQUIRED, _tag("a", expansion=Expansion.FINITE)], "More than one"),
        (_REQUIRED[:2], "No official tag declares expansion"),
    ],
)
def test_inconsistent_declarations_are_rejected(tags: list[OfficialTag], problem: str) -> None:
    with pytest.raises(ValueError, match=problem):
        OfficialTags(tags)


def test_archived_tags_free_their_name() -> None:
    OfficialTags([*_REQUIRED, _tag("a", name="Same", archived=True), _tag("b", name="Same")])


def test_revision_follows_definitions() -> None:
    renamed = OfficialTags(replace(tag, name=f"{tag.name}!") if tag.key == "iris" else tag for tag in OFFICIAL_TAGS)

    assert OfficialTags(OFFICIAL_TAGS).revision == OFFICIAL_TAGS.revision
    assert renamed.revision != OFFICIAL_TAGS.revision


def test_implied_patterns_are_left_out() -> None:
    assert OFFICIAL_TAGS.without_implied(["hidden_sand", "sand", "funnel"]) == {"hidden_sand", "funnel"}
    assert OFFICIAL_TAGS.without_implied(["sand"]) == {"sand"}
