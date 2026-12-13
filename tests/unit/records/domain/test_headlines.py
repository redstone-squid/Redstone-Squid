from squid.core.records.domain.build_records import headline_titles
from squid.core.records.domain.categories import CategoryIdentity, DoorShape


def test_headlines_are_the_records_no_broader_record_implies() -> None:
    door = CategoryIdentity(DoorShape("3x3", "Door"))
    slime = CategoryIdentity(door.shape, (5,))
    fast = CategoryIdentity(door.shape, (7,), ((7, "at_most", "10"),))
    faster = CategoryIdentity(door.shape, (7,), ((7, "at_most", "4"),))
    faster_slime = CategoryIdentity(door.shape, (5, 7), ((7, "at_most", "4"),))
    other_shape = CategoryIdentity(DoorShape("4x4", "Door"), (5,))

    # Two trade-offs (fast, slime), each implying narrower ones.
    held = [(2, slime), (3, fast), (4, faster), (5, faster_slime), (6, other_shape)]
    assert headline_titles((id_, "smallest", category, None) for id_, category in held) == {2, 3, 6}
    # A broader record in another criterion or another scope implies nothing.
    assert headline_titles([(1, "smallest", door, None), (2, "fastest", slime, None), (3, "smallest", slime, 9)]) == {
        1,
        2,
        3,
    }
