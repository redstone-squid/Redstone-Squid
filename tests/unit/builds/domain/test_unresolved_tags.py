"""Unresolved tag names stay unique by normalized name."""

from squid.core.builds.domain import UnresolvedTags


def test_adding_keeps_the_first_spelling_and_field_of_each_name() -> None:
    names = UnresolvedTags().add(
        restrictions=[("component_restrictions", "No  Slime"), ("wiring_placement_restrictions", "no slime")],
        patterns=["Spiral", "spiral", "  "],
    )

    assert names.restrictions == (("component_restrictions", "No  Slime"),)
    assert names.patterns == ("Spiral",)


def test_retain_keeps_names_still_unknown_by_normalized_form() -> None:
    names = UnresolvedTags(
        restrictions=(("component_restrictions", "No Slime"), ("animated_restrictions", "Smooth")),
        patterns=("Spiral", "Regular"),
    )

    kept = names.retain(restrictions=frozenset({"no slime"}), patterns=frozenset({"spiral"}))

    assert kept == UnresolvedTags(restrictions=(("component_restrictions", "No Slime"),), patterns=("Spiral",))


def test_retain_keeps_showcase_names_which_restriction_resolution_never_sees() -> None:
    names = UnresolvedTags(showcase=("Tiny",))

    assert names.retain(restrictions=frozenset(), patterns=frozenset()) == names
