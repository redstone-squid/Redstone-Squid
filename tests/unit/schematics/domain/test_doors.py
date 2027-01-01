import pytest

from squid.core.schematics.domain.doors.detection import detect_cycle
from squid.core.schematics.domain.models import Vector3

STONE = "minecraft:stone"
GLASS = "minecraft:glass"
FULL = {STONE, GLASS}


def framed(profile: set[tuple[int, int]], depth: int) -> dict[Vector3, str]:
    return {
        (x + dx, y + dy, z): STONE
        for x, y in profile
        for z in range(depth)
        for dx, dy in ((0, 1), (1, 0), (-1, 0), (0, -1))
        if (x + dx, y + dy) not in profile
    }


@pytest.mark.parametrize("reverse", [False, True])
def test_irregular_mixed_panel_and_extra_layer(reverse: bool) -> None:
    profile = {(-2, 5), (-2, 6), (-1, 5)}
    opened = framed(profile, 3)
    panel = {(x, y, z): GLASS if (x + y) % 2 else STONE for x, y in profile for z in (1, 2)}
    closed = opened | panel
    first, second = (closed, opened) if reverse else (opened, closed)
    result = detect_cycle(first, second, first, FULL)
    (candidate,) = result.candidates
    assert candidate.axis == 2
    assert candidate.closed_endpoint == ("initial" if reverse else "actuated")
    assert candidate.seal == "sealed"
    assert candidate.opening_sizes == {(2, 2)}
    assert not candidate.agreed_blocks
    assert set(candidate.disputed_blocks) == set(panel)
    assert {m.depth for m in candidate.patterns if m.arrangement == "flat"} == {1, 2}
    assert all("checkerboard" not in match.compositions for match in candidate.patterns)


def test_partial_panel_keeps_the_whole_hallway_and_reports_no_pattern() -> None:
    profile = {(x, y) for x in range(3) for y in range(3)}
    opened = framed(profile, 3)
    closed = opened | {(x, y, 1): STONE for x in range(2) for y in range(2)}
    (candidate,) = detect_cycle(opened, closed, opened, FULL).candidates
    assert candidate.opening_sizes == {(3, 3)}
    assert candidate.seal == "passage_remains"
    assert not candidate.patterns


def test_funnel_uses_all_depths_and_excludes_remote_sheet() -> None:
    profile = {(x, y) for x in range(5) for y in range(5)}
    opened = framed(profile, 4)
    funnel = {(x, y, min(x, y, 4 - x, 4 - y)): STONE for x, y in profile}
    machinery = {(x + 20, y, 1): GLASS for x, y in profile}
    (candidate,) = detect_cycle(opened, opened | funnel | machinery, opened, FULL).candidates
    assert candidate.patterns[0].arrangement == "stepped_funnel"
    assert set(candidate.agreed_blocks) == set(funnel)


@pytest.mark.parametrize(("layers", "expected"), [({1}, "stargate"), ({0, 1, 2}, "full_stargate")])
def test_stargate_needs_both_rings_and_a_changed_lining(layers: set[int], expected: str) -> None:
    profile = {(x, y) for x in range(3) for y in range(3)}
    frame = framed(profile, 3)
    outer = framed({(x, y) for x, y, _ in frame} | profile, 3)
    opened = outer | {p: GLASS if p[2] in layers else STONE for p in frame}
    closed = outer | frame | {(x, y, 1): GLASS for x, y in profile}
    (candidate,) = detect_cycle(opened, closed, opened, FULL).candidates
    (panel,) = candidate.patterns
    assert panel.hallway_patterns == (expected,)
    broken = opened | {(-2, 1, 1): GLASS}
    (candidate,) = detect_cycle(broken, closed, broken, FULL).candidates
    assert not candidate.patterns[0].hallway_patterns


def test_full_checkerboard_requires_quartz_like_backing() -> None:
    profile = {(x, y) for x in range(5) for y in range(5)}
    opened = framed(profile, 3)
    face = {(x, y, 0): STONE for x, y in profile if (x + y) % 2 == 0}
    backing = {(x, y, 1): STONE for x, y in profile if (x + y) % 2}
    for extra, full in [({}, False), (backing, True), (dict.fromkeys(backing, GLASS), False)]:
        (candidate,) = detect_cycle(opened, opened | face | extra, opened, FULL).candidates
        names = {m.arrangement for m in candidate.patterns}
        assert ("checkerboard" in names) == (not extra)
        assert ("full_checkerboard" in names) == full


def test_frameless_door_is_sized_by_its_largest_panel() -> None:
    panel = {(x, y, 0): STONE for x in range(4) for y in range(3)}
    opened = {(9, 0, 0): GLASS}
    closed = opened | panel | {(7, 0, 0): STONE, (-3, 1, 0): "minecraft:slime_block"}
    (candidate,) = detect_cycle(opened, closed, opened, FULL | {"minecraft:slime_block"}).candidates
    assert not candidate.framed
    assert candidate.opening_sizes == {(4, 3)}
    assert {match.pattern_keys for match in candidate.patterns} == {("regular",)}


@pytest.mark.parametrize(("layers", "expected"), [({1}, "semi_tnt"), ({0, 1, 2}, "full_tnt")])
def test_tnt_patterns_need_a_tnt_frame(layers: set[int], expected: str) -> None:
    tnt = "minecraft:tnt"
    profile = {(x, y) for x in range(3) for y in range(3)}
    plain = framed(profile, 3)
    opened = {p: tnt if p[2] in layers else STONE for p in plain}
    panel = {(x, y, 1): tnt for x, y in profile}
    for frame, keys in ((opened, (expected,)), (plain, ())):
        (candidate,) = detect_cycle(frame, frame | panel, frame, FULL | {tnt}).candidates
        assert {match.pattern_keys for match in candidate.patterns} == {keys}
