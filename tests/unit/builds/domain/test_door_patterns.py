from squid.core.builds.domain.door_patterns import (
    FUNNEL,
    PANEL,
    CellRequirement,
    ContentRule,
    FrameTransform,
    Opening,
    Pattern,
    PatternRules,
    Phase,
    Region,
    SeamlessCheck,
    SeamlessTier,
    door_compositions,
)


def test_composition_binds_rotated_selector_to_funnel_and_defaults_once() -> None:
    def stripe(opening: Opening) -> tuple[PatternRules]:
        assert (opening.width, opening.height, opening.depth) == (5, 3, 2)
        row = frozenset((x, 1) for x in range(opening.width))
        return (PatternRules(contents=(ContentRule(Region.DOOR_BLOCKS, Phase.CLOSED, "glass", row),)),)

    vertical = Pattern(stripe).transformed(FrameTransform.VERTICAL)
    opening = Opening.rectangle(3, 5, 2)
    template = FUNNEL.compose(vertical).template_for(opening, {})
    assert template == vertical.compose(FUNNEL).template_for(opening, {})
    assert {r.cell for r in template.requirements if r.material == "glass"} == {
        (1, 0, 0),
        (1, 1, 1),
        (1, 2, 1),
        (1, 3, 1),
        (1, 4, 0),
    }
    glass_face = template.match(lambda phase, cell, material: material != "quartz_like")
    assert len(glass_face.contradicted) == 10
    cropped = template.match(lambda phase, cell, material: None if cell[0] == 0 else True)
    assert cropped.unknown
    assert not cropped.contradicted
    assert not cropped.supported


def test_seamless_tiers_use_only_their_own_views_and_hallway_defaults() -> None:
    opening = Opening.rectangle(1, 1)
    hallway = Pattern(
        lambda opening: (
            PatternRules(contents=(ContentRule(Region.FLOOR, Phase.OPEN, "quartz_like", hallway_default=True),)),
        )
    )
    template = PANEL.compose(hallway).template_for(opening, {Region.FLOOR: frozenset({(0, -1, 0)})})
    match = template.match(lambda *_: True)
    assert match.supported
    assert SeamlessTier.SEMI.assess(match, lambda *_: False, lambda *_: True) is True
    assert SeamlessTier.FULL.assess(match, lambda *_: False, lambda *_: True) is False
    assert (
        SeamlessTier.SUPER.assess(
            match, lambda *_: True, lambda check, _: None if check == SeamlessCheck.DURING_CLOSING else True
        )
        is None
    )
    explicit = Pattern(lambda opening: (PatternRules(contents=(ContentRule(Region.FLOOR, Phase.OPEN, "carpet"),)),))
    carpet = hallway.compose(explicit).template_for(opening, {Region.FLOOR: frozenset({(0, -1, 0)})})
    assert not carpet.hallway_defaults
    assert carpet.requirements == {CellRequirement(Phase.OPEN, (0, -1, 0), "carpet")}
    assert not explicit.template_for(opening, {}).match(lambda *_: True).supported


def test_hallway_arrangement_checks_the_outline_in_its_own_frame() -> None:
    outline = frozenset({(0, 0), (1, 0), (2, 0), (0, 1)})
    shape = Pattern(lambda opening: (PatternRules(passage_outline=outline),))
    rotated = shape.transformed(FrameTransform.VERTICAL)
    opening = Opening(2, 3, frozenset({(1, 0), (1, 1), (1, 2), (0, 0)}))
    assert rotated.template_for(opening, {}).match(lambda *_: True).supported
    assert not shape.template_for(opening, {}).match(lambda *_: True).supported


def test_named_glass_stripe_follows_the_funnel_depth() -> None:
    opening = Opening.rectangle(5, 5)
    rule = dict(door_compositions(opening))["glass_stripe"]
    template = FUNNEL.compose(Pattern.with_contents(rule)).template_for(opening, {})
    assert {r.cell for r in template.requirements if r.material == "glass"} == {
        (2, 0, 0),
        (2, 1, 1),
        (2, 2, 2),
        (2, 3, 1),
        (2, 4, 0),
    }
    assert len([r for r in template.requirements if r.material == "quartz_like"]) == 20


def test_center_sizes_follow_the_documented_cross_sections() -> None:
    rules = dict(door_compositions(Opening.rectangle(4, 6)))
    assert rules["center_glass"].columns == {(1, 2), (2, 2), (1, 3), (2, 3)}
    assert "glass_stripe" not in rules
    assert "center_glass" not in dict(door_compositions(Opening.rectangle(3, 4)))
