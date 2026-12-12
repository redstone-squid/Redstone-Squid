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


def test_sissy_bar_pattern_allows_a_passage_and_partial_blocks_cannot_prove_a_seal() -> None:
    profile = {(x, y) for x in range(3) for y in range(3)}
    opened = framed(profile, 3)
    bar = {(x, 1, 1): STONE for x in range(3)}
    (candidate,) = detect_cycle(opened, opened | bar, opened, FULL).candidates
    assert candidate.seal == "passage_remains"
    assert [match.arrangement for match in candidate.patterns] == ["sissy_bar"]
    partial = {(x, y, 1): "minecraft:oak_slab[type=bottom]" for x, y in profile}
    (candidate,) = detect_cycle(opened, opened | partial, opened, FULL).candidates
    assert candidate.seal == "unknown"
    assert not detect_cycle(opened, opened | partial, opened | partial, FULL).candidates


def test_plug_fits_the_narrow_part_of_a_tapered_hallway() -> None:
    wide = {(x, 0) for x in range(-1, 2)}
    opened = framed(wide, 1) | {(x, y, 1): state for (x, y, _), state in framed({(0, 0)}, 1).items()}
    closed = opened | {(0, 0, 1): GLASS}

    (door,) = detect_cycle(opened, closed, opened, FULL).candidates
    assert door.seal == "sealed"
    assert door.opening_sizes == {(1, 1)}
    assert door.agreed_blocks == ((0, 0, 1),)


@pytest.mark.parametrize(
    ("pattern", "insert", "selection"),
    [
        ("glass", "purple_stained_glass", "all"),
        ("sand", "yellow_concrete_powder", "all"),
        ("full_lamp", "redstone_lamp[lit=false]", "all"),
        ("glass_stripe", "glass", "stripe"),
        ("center_glass", "glass", "center"),
        ("redstone_block_center", "redstone_block", "center"),
        ("lamp", "redstone_lamp[lit=true]", "center"),
        ("", "glass_pane", "stripe"),
    ],
)
def test_composition_on_a_translated_funnel(pattern: str, insert: str, selection: str) -> None:
    profile = {(x, y) for x in range(-4, 1) for y in range(6, 11)}
    opened = framed(profile, 4)
    door = {}
    for x, y in profile:
        selected = selection == "all" or (x == -2 and (selection == "stripe" or y == 8))
        depth = min(x + 4, -x, y - 6, 10 - y)
        door[x, y, depth] = "minecraft:" + insert if selected else "minecraft:quartz_block"
    (candidate,) = detect_cycle(opened, opened | door, opened, FULL).candidates
    (funnel,) = candidate.patterns
    assert funnel.compositions == ((pattern,) if pattern else ())


def test_layered_stripe_requires_the_same_columns_at_every_depth() -> None:
    profile = {(x, y) for x in range(3) for y in range(3)}
    opened = framed(profile, 4)
    door = {(x, y, z): GLASS if x == 1 else STONE for x, y in profile for z in (1, 2)}
    door[1, 0, 2] = STONE
    (candidate,) = detect_cycle(opened, opened | door, opened, FULL).candidates
    assert [(m.depth, m.compositions) for m in candidate.patterns if m.arrangement == "flat"] == [
        (1, ("glass_stripe",)),
        (2, ()),
    ]
    assert [m.compositions for m in candidate.patterns if m.arrangement == "layered"] == [()]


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


@pytest.mark.parametrize(
    ("width", "tracks", "expected"),
    [(4, {1}, "rail"), (4, {2}, "rail"), (5, {1, 3}, "dual_rail"), (4, {1, 2}, "dual_rail")],
)
def test_tracks_in_open_hallway(width: int, tracks: set[int], expected: str) -> None:
    profile = {(x, y) for x in range(width) for y in range(3)}
    opened = framed(profile, 3) | {(x, 0, z): "minecraft:rail[shape=north_south]" for x in tracks for z in range(3)}
    closed = opened | {(x, y, 1): "minecraft:sand" for x, y in profile}
    (candidate,) = detect_cycle(opened, closed, opened, FULL | {"minecraft:sand"}).candidates
    (panel,) = candidate.patterns
    assert panel.hallway_patterns == (expected, "hidden_sand")


@pytest.mark.parametrize("facing", [-1, 1])
def test_bar_recedes_from_both_edges(facing: int) -> None:
    profile = {(x, y) for x in range(3) for y in range(5)}
    opened = framed(profile, 5)
    closed = opened | {(x, y, 2 + facing * min(y, 4 - y)): STONE for x, y in profile}
    (candidate,) = detect_cycle(opened, closed, opened, FULL).candidates
    assert [(m.arrangement, m.facing) for m in candidate.patterns] == [("bar", facing)]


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


@pytest.mark.parametrize("size", [3, 4, 5, 6])
def test_onion_and_plain_iris_can_coincide(size: int) -> None:
    profile = {(x, y) for x in range(size) for y in range(size)}
    opened = framed(profile, 1)
    ring = {(x, y, 0): STONE for x, y in profile if min(x, y, size - 1 - x, size - 1 - y) == 0}
    (candidate,) = detect_cycle(opened, opened | ring, opened, FULL).candidates
    matches = {(m.arrangement, m.modifiers) for m in candidate.patterns}
    assert ("onion", ()) in matches
    assert (("flat", ("iris",)) in matches) == (size <= 4)


def test_iris_funnel_can_lose_its_deepest_layer() -> None:
    profile = {(x, y) for x in range(5) for y in range(5)}
    opened = framed(profile, 2)
    funnel = {(x, y, min(x, y, 4 - x, 4 - y)): GLASS for x, y in profile if (x, y) != (2, 2)}
    (candidate,) = detect_cycle(opened, opened | funnel, opened, FULL).candidates
    (match,) = candidate.patterns
    assert match.arrangement == "stepped_funnel"
    assert match.modifiers == ("iris",)
    assert match.compositions == ("glass",)
    assert set(match.blocks) == set(funnel)


def test_iris_must_stay_clear_beyond_the_panel() -> None:
    profile = {(x, y) for x in range(5) for y in range(5)}
    opened = framed(profile, 2)
    panel = {(x, y, z): STONE for x, y in profile if (x, y) != (2, 2) for z in (0, 1)}
    (candidate,) = detect_cycle(opened, opened | panel, opened, FULL).candidates
    assert any(m.arrangement == "layered" and m.modifiers == ("iris",) for m in candidate.patterns)
    (blocked,) = detect_cycle(opened, opened | panel | {(2, 2, 1): STONE}, opened, FULL).candidates
    assert all(not m.modifiers for m in blocked.patterns)
