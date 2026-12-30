from squid.core.catalogue.domain.titles import CatalogueName, FormalHeading
from squid.core.records.domain import RecordCriterion, RecordRelease
from squid.core.records.domain.categories import CategoryIdentity, DoorShape
from squid.core.records.domain.holdings import Holding, RestrictionGroup, headline_records


def test_headlines_are_the_records_no_broader_record_implies() -> None:
    door = CategoryIdentity(DoorShape("3x3", "Door"))
    slime = CategoryIdentity(door.shape, (5,))
    fast = CategoryIdentity(door.shape, (7,), ((7, "at_most", "10"),))
    faster = CategoryIdentity(door.shape, (7,), ((7, "at_most", "4"),))
    faster_slime = CategoryIdentity(door.shape, (5, 7), ((7, "at_most", "4"),))
    other_shape = CategoryIdentity(DoorShape("4x4", "Door"), (5,))

    # Two trade-offs (fast, slime), each implying narrower ones.
    held = [(2, slime), (3, fast), (4, faster), (5, faster_slime), (6, other_shape)]
    assert headline_records((id_, "smallest", category, None) for id_, category in held) == {2, 3, 6}
    # A broader record in another criterion or another scope implies nothing.
    assert headline_records([(1, "smallest", door, None), (2, "fastest", slime, None), (3, "smallest", slime, 9)]) == {
        1,
        2,
        3,
    }


def test_groups_list_headlines_held_now_first() -> None:
    def name(text: str) -> CatalogueName:
        return CatalogueName(FormalHeading(text, None), text)

    def title(id_: int, family: str, *restrictions: str, **scope: object) -> Holding:
        full = name(" ".join((family, *restrictions)))
        return Holding(
            id_,
            full,
            "Java",
            criterion=RecordCriterion.SMALLEST,
            unrestricted_name=name(family),
            category_name=full,
            restrictions=restrictions,
            **scope,  # type: ignore[arg-type]
        )

    old = RecordRelease(1, 1, 16, 4)
    groups = RestrictionGroup.group(
        [
            title(1, "Smallest 5x5 Door", release=old, headline=True),
            title(2, "Smallest 5x5 Door", "No Slime", "Contained", all_time=True, headline=True),
            title(3, "Smallest 5x5 Door", "No Slime", all_time=True, headline=True),
            title(4, "Smallest 5x5 Door", "No Slime", "No Clocks", all_time=True),
            title(5, "Smallest 3x3 Door", "Contained", headline=True),
            title(6, "Smallest 4x4 Door", "Contained", release=old, headline=True),
        ]
    )

    # Non-headline titles are left out. Held now leads, then older releases, then former.
    assert [(f.name.inline, [t.record_id for t in f.holdings]) for f in groups] == [
        ("Smallest 5x5 Door", [3, 2, 1]),
        ("Smallest 4x4 Door", [6]),
        ("Smallest 3x3 Door", [5]),
    ]
