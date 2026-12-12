import pytest

from squid.core.builds.domain.door_patterns import Opening, arrangements
from squid.core.builds.domain.hallway_patterns import hallway_outlines


@pytest.mark.parametrize(
    ("name", "rows"),
    [("cave", ["01210", "12321", "23432", "12321", "01210"]), ("checkerboard", ["0.0", ".0.", "0.0"])],
)
def test_depth_from_front(name: str, rows: list[str]) -> None:
    opening = Opening.rectangle(len(rows[0]), len(rows))
    pattern = next(pattern for key, facing, pattern in arrangements(opening) if key == name and facing >= 0)
    template = pattern.template_for(opening, {})
    assert template.door_blocks == {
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
    shapes = dict(hallway_outlines(len(rows[0]), len(rows)))
    assert shapes[key] == {(x, y) for y, row in enumerate(reversed(rows)) for x, c in enumerate(row) if c == "#"}
