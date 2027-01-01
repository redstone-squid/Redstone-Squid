from squid.core.schematics.domain.layout import ComponentLayout

type Position = tuple[int, int, int]


def _layout(torch: Position, repeater: Position, facing: str, *, delay: str = "2", filler: str = "minecraft:stone"):
    return ComponentLayout.from_blocks(
        [
            ("minecraft:redstone_torch", {"lit": "true"}, torch),
            ("minecraft:repeater", {"facing": facing, "delay": delay, "powered": "false"}, repeater),
            (filler, {}, (0, 0, 0)),
        ]
    )


def test_copies_of_a_mechanism_share_a_layout_and_a_changed_setting_does_not() -> None:
    original = _layout((0, 1, 0), (2, 1, 1), "east")
    assert _layout((9, 5, 9), (8, 5, 11), "south", filler="minecraft:glass") == original
    assert _layout((0, 1, 0), (-2, 1, 1), "west") == original
    assert _layout((0, 1, 0), (2, 1, 1), "east", delay="3") != original
    assert _layout((0, 1, 0), (2, 1, 1), "west") != original
