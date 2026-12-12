import pytest

from squid.core.builds.domain.door_patterns import FUNNEL, IRIS, ONION, PANEL, Opening, Phase, arrangements
from squid.core.builds.domain.hallway_patterns import hallway_outlines


@pytest.mark.parametrize(
    ("name", "rows"),
    [
        ("asdjke", ["000", "011", "010"]),
        ("corner", ["000", "011", "012"]),
        ("cave", ["01210", "12321", "23432", "12321", "01210"]),
        ("dual_cave_corner", ["210", "121", "012"]),
        ("gold_play_button", ["01000", "01100", "01110", "01100", "01000"]),
        ("windows", ["21", "10"]),
        ("pitch", ["222", "111", "000"]),
        ("yaw", ["210", "210", "210"]),
        ("bar", ["000", "111", "222", "222", "111", "000"]),
        ("vertical_bar", ["01210"] * 3),
        ("sissy_bar", ["...", "000", "...", "000", "...", "000", "..."]),
        ("checkerboard", ["0.0", ".0.", "0.0"]),
        ("full_checkerboard", ["010", "101", "010"]),
    ],
)
def test_depth_from_front(name: str, rows: list[str]) -> None:
    opening = Opening.rectangle(len(rows[0]), len(rows))
    pattern = next(pattern for key, facing, pattern in arrangements(opening) if key == name and facing >= 0)
    template = pattern.template_for(opening, {})
    assert template.door_blocks == {
        (x, y, int(z)) for y, row in enumerate(reversed(rows)) for x, z in enumerate(row) if z != "."
    }


@pytest.mark.parametrize("size", [5, 6, 7, 8])
def test_vortex_seals_the_steps_and_rotates(size: int) -> None:
    opening = Opening.rectangle(size, size)
    pattern = next(pattern for key, facing, pattern in arrangements(opening) if key == "vortex" and facing == 1)
    blocks = pattern.template_for(opening, {}).door_blocks
    assert {(y, size - 1 - x, z) for x, y, z in blocks} == blocks
    assert {(x, y) for x, y, _ in blocks} == opening.outline
    assert {z for x, y, z in blocks if x == y == size // 2} == {(size - 1) // 2}
    assert {(0, size - 3, 0), (0, size - 3, 1)} <= blocks
    for x, y in opening.outline:
        if x:
            left = {z for a, b, z in blocks if (a, b) == (x - 1, y)}
            right = {z for a, b, z in blocks if (a, b) == (x, y)}
            assert min(abs(a - b) for a in left for b in right) <= 1


def test_vault_shares_only_the_center_layer() -> None:
    opening = Opening.rectangle(5, 5)
    pattern = next(pattern for key, _, pattern in arrangements(opening) if key == "vault")
    blocks = pattern.template_for(opening, {}).door_blocks
    assert len(blocks) == 49
    assert {(x, y) for x, y, z in blocks if z == 2} == {(2, 2)}
    assert {(x, y, 4 - z) for x, y, z in blocks} == blocks


@pytest.mark.parametrize(
    ("key", "rows"),
    [
        ("banana", ["....#", "...##", "..###", ".###.", "###.."]),
        ("triangle", ["..#..", ".###.", "#####"]),
        ("right_triangle", ["#..", "##.", "###"]),
        ("diamond", ["..##..", ".####.", "######", "######", ".####.", "..##.."]),
        ("diamond", ["..#..", ".###.", "#####", ".###.", "..#.."]),
    ],
)
def test_hallway_outline(key: str, rows: list[str]) -> None:
    shapes = dict(hallway_outlines(len(rows[0]), len(rows)))
    assert shapes[key] == {(x, y) for y, row in enumerate(reversed(rows)) for x, c in enumerate(row) if c == "#"}


@pytest.mark.parametrize(("size", "center"), [(5, {(2, 2)}), (6, {(2, 2), (2, 3), (3, 2), (3, 3)})])
def test_iris_cuts_through_every_remaining_layer(size: int, center: set[tuple[int, int]]) -> None:
    opening = Opening.rectangle(size, size)
    assert IRIS.template_for(opening, {}) == PANEL.iris().template_for(opening, {})
    template = FUNNEL.iris().template_for(opening, {})
    assert template.door_blocks == {
        cell for cell in FUNNEL.template_for(opening, {}).door_blocks if cell[:2] not in center
    }
    assert {r.cell for r in template.requirements if r.phase == Phase.CLOSED and r.material == "air"} == {
        (x, y, z) for x, y in center for z in (0, 1)
    }


def test_onion_leaves_the_entire_interior_clear() -> None:
    opening = Opening.rectangle(6, 5)
    assert not opening.center
    template = ONION.template_for(opening, {})
    assert len(template.door_blocks) == 18
    assert {r.cell for r in template.requirements if r.phase == Phase.CLOSED and r.material == "air"} == {
        (x, y, 0) for x in range(1, 5) for y in range(1, 4)
    }
