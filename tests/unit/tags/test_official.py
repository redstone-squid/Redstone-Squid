"""Git's official tag declarations must be consistent before anything syncs them."""

from dataclasses import replace

import pytest

from squid.core.tags.domain import TagSemanticKind
from squid.core.tags.domain.official import Expansion, OfficialTag, OfficialTags
from squid.core.tags.official import OFFICIAL_TAGS


def test_declarations_load() -> None:
    assert {OFFICIAL_TAGS.expansion(kind).key for kind in Expansion} == OFFICIAL_TAGS.expansion_keys


def _tag(key: str, **changes: object) -> OfficialTag:
    return replace(OfficialTag(key=key, name=key.title(), kind=TagSemanticKind.PATTERN), **changes)  # type: ignore[arg-type]


_EXPANSIONS = [_tag(kind.value, expansion=kind) for kind in Expansion]


@pytest.mark.parametrize(
    ("tags", "problem"),
    [
        ([*_EXPANSIONS, _tag("a", name="Same"), _tag("b", name="same")], "share a name"),
        ([*_EXPANSIONS, _tag("a", is_a=("missing",))], "unknown tag"),
        ([*_EXPANSIONS, _tag("a", expansion=Expansion.FINITE)], "More than one"),
        (_EXPANSIONS[:2], "No official tag declares expansion"),
    ],
)
def test_inconsistent_declarations_are_rejected(tags: list[OfficialTag], problem: str) -> None:
    with pytest.raises(ValueError, match=problem):
        OfficialTags(tags)


def test_archived_tags_free_their_name() -> None:
    OfficialTags([*_EXPANSIONS, _tag("a", name="Same", archived=True), _tag("b", name="Same")])


def test_revision_follows_definitions() -> None:
    renamed = OfficialTags(replace(tag, name=f"{tag.name}!") if tag.key == "iris" else tag for tag in OFFICIAL_TAGS)

    assert OfficialTags(OFFICIAL_TAGS).revision == OFFICIAL_TAGS.revision
    assert renamed.revision != OFFICIAL_TAGS.revision
