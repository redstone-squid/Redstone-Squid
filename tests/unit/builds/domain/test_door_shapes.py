import pytest

from squid.core.builds.domain.door_patterns import Opening
from squid.core.builds.domain.hallway_patterns import HallwaySlice, HallwayView
from squid.core.builds.domain.pattern_catalogue import (
    ARRANGEMENTS,
    COMPOSITIONS,
    HALLWAY_PATTERNS,
    UNDETECTED,
)
from squid.core.tags.domain import TagSemanticKind
from squid.core.tags.official import OFFICIAL_TAGS


def test_every_official_pattern_is_detected_or_listed_as_undetected() -> None:
    official = {
        tag.key
        for tag in OFFICIAL_TAGS
        if tag.kind is TagSemanticKind.PATTERN and "door" in tag.applies_to and not tag.archived
    }
    detected = {"iris", "regular"}.union(
        *(entry.keys for entry in ARRANGEMENTS), (entry.key for entry in (*COMPOSITIONS, *HALLWAY_PATTERNS))
    )
    assert not detected & UNDETECTED
    assert detected | UNDETECTED == official


@pytest.mark.parametrize(
    ("name", "rows"),
    [("cave", ["01210", "12321", "23432", "12321", "01210"]), ("checkerboard", ["0.0", ".0.", "0.0"])],
)
def test_depth_from_front(name: str, rows: list[str]) -> None:
    opening = Opening.rectangle(len(rows[0]), len(rows))
    arrangement = next(entry for entry in ARRANGEMENTS if entry.name == name and entry.applies_to(opening))
    assert arrangement.shape.template_for(opening, {}).door_blocks == {
        (x, y, int(z)) for y, row in enumerate(reversed(rows)) for x, z in enumerate(row) if z != "."
    }


@pytest.mark.parametrize(
    ("key", "rows"),
    [
        ("triangle", ["..#..", ".###.", "#####"]),
        ("diamond", ["..##..", ".####.", "######", "######", ".####.", "..##.."]),
    ],
)
def test_hallway_outline(key: str, rows: list[str]) -> None:
    outline = frozenset((x, y) for y, row in enumerate(reversed(rows)) for x, c in enumerate(row) if c == "#")
    nothing = frozenset[str]()
    section = HallwaySlice(Opening(len(rows[0]), len(rows), outline), nothing, nothing, nothing, frozenset())
    assert [entry.key for entry in HALLWAY_PATTERNS if entry.test(HallwayView(section, (section,)))] == [key]
