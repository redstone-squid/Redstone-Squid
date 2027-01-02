"""Git's official tag declarations must be consistent before anything syncs them."""

from dataclasses import replace
from pathlib import Path

import pytest

from squid.core.records.domain.models import RECORD_KINDS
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
        ([*_REQUIRED, _tag("a", implies=("missing",))], "unknown tag"),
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


def test_implied_tags_follow_chains_on_each_kind() -> None:
    assert OFFICIAL_TAGS.implied_keys(["semi_seamless"], "door") == {"quart_seamless", "dentless", "minor_dents_only"}
    assert "flush" in OFFICIAL_TAGS.implied_keys(["full_seamless"], "extender")
    assert "flush" not in OFFICIAL_TAGS.implied_keys(["full_seamless"], None)
    assert OFFICIAL_TAGS.without_implied(["hidden_sand", "sand", "funnel"], "door") == {"hidden_sand", "funnel"}
    assert OFFICIAL_TAGS.without_implied(["sand"], "door") == {"sand"}


def test_record_digests_change_only_for_kinds_an_edit_affects() -> None:
    def changed(key: str, **edit: object) -> set[str]:
        edited = OfficialTags(replace(tag, **edit) if tag.key == key else tag for tag in OFFICIAL_TAGS)  # type: ignore[arg-type]
        return {kind for kind in RECORD_KINDS if edited.record_digest(kind) != OFFICIAL_TAGS.record_digest(kind)}

    assert changed("iris", aliases=("eye",), description="Changed.") == set()
    # Full Seamless reaches Flush through this one, but only on extenders.
    assert changed("quart_seamless", implies=()) == {"extender"}
    # The database doesn't store incompatible tags, so only the digest notices this.
    assert changed("semi_seamless", incompatible=("glass",)) == {"door"}
