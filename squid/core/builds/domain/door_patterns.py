"""Door patterns in frame-local coordinates (across, up, depth from the reference plane)."""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum

from squid.core.errors import ValidationError

type Point = tuple[int, int]
type Cell = tuple[int, int, int]


@dataclass(frozen=True, slots=True)
class Opening:
    """The measured or proposed cross-section, with its lower left corner at (0, 0)."""

    width: int
    height: int
    outline: frozenset[Point]
    depth: int | None = None

    def __post_init__(self) -> None:
        if self.depth is not None and self.depth < 1:
            msg = "Opening depth must be positive when known."
            raise ValidationError(msg)
        if not self.outline:
            msg = "An opening needs a nonempty outline."
            raise ValidationError(msg)
        xs, ys = zip(*self.outline, strict=True)
        if (min(xs), min(ys), max(xs) + 1, max(ys) + 1) != (0, 0, self.width, self.height):
            msg = "The opening dimensions must bound the local outline."
            raise ValidationError(msg)

    @classmethod
    def rectangle(cls, width: int, height: int, depth: int | None = None) -> Opening:
        return cls(width, height, frozenset((x, y) for x in range(width) for y in range(height)), depth)

    @property
    def center(self) -> frozenset[Point]:
        """Return the 1x1 or 2x2 square strictly inside the opening, if present."""
        w, h = self.width, self.height
        if w % 2 != h % 2:
            return frozenset()
        square = frozenset((x, y) for x in range((w - 1) // 2, w // 2 + 1) for y in range((h - 1) // 2, h // 2 + 1))
        return square if square < self.outline else frozenset()


class Phase(StrEnum):
    OPEN = "open"
    CLOSED = "closed"


class Region(StrEnum):
    DOOR_BLOCKS = "door_blocks"
    PASSAGE = "passage"
    FRAME = "frame"
    FLOOR = "floor"


type HallwayLayout = Mapping[Region, frozenset[Cell]]


@dataclass(frozen=True, slots=True)
class ContentRule:
    """Restrict a material on a region, optionally within selected face columns."""

    region: Region
    phase: Phase
    material: str
    columns: frozenset[Point] | None = None
    hallway_default: bool = False

    def __post_init__(self) -> None:
        if self.hallway_default and (self.region == Region.DOOR_BLOCKS or self.material not in {"air", "quartz_like"}):
            msg = "Only ordinary hallway air and quartz-like expectations can be defaults."
            raise ValidationError(msg)


@dataclass(frozen=True, slots=True)
class PatternRules:
    door_blocks: frozenset[Cell] = frozenset()
    clear: frozenset[Cell] = frozenset()
    contents: tuple[ContentRule, ...] = ()
    passage_outline: frozenset[Point] | None = None


@dataclass(frozen=True, slots=True)
class CellRequirement:
    phase: Phase
    cell: Cell
    material: str


@dataclass(frozen=True, slots=True)
class DoorTemplate:
    door_blocks: frozenset[Cell]
    requirements: frozenset[CellRequirement]
    unresolved: frozenset[Region]
    fits_opening: bool
    hallway_defaults: frozenset[CellRequirement]
    unresolved_defaults: frozenset[Region]

    def match(self, observe: Callable[[Phase, Cell, str], bool | None]) -> TemplateMatch:
        """Ask about each requirement. None means the observation cannot settle it."""
        contradicted = set[CellRequirement]()
        unknown = set[CellRequirement]()
        for requirement in self.requirements:
            result = observe(requirement.phase, requirement.cell, requirement.material)
            if result is None:
                unknown.add(requirement)
            elif not result:
                contradicted.add(requirement)
        return TemplateMatch(self, frozenset(contradicted), frozenset(unknown))


@dataclass(frozen=True, slots=True)
class TemplateMatch:
    template: DoorTemplate
    contradicted: frozenset[CellRequirement]
    unknown: frozenset[CellRequirement]

    @property
    def supported(self) -> bool:
        return self.template.fits_opening and not (self.contradicted or self.unknown or self.template.unresolved)


@dataclass(frozen=True, slots=True)
class Pattern:
    """Contributors run at one opening. Region references bind after composition."""

    rules_for: Callable[[Opening], Iterable[PatternRules]]

    @classmethod
    def with_contents(cls, *rules: ContentRule) -> Pattern:
        return cls(lambda opening: (PatternRules(contents=rules),))

    @classmethod
    def surface(cls, depth: Callable[[int, int, int, int], int]) -> Pattern:
        """Place one block per column from x, y, width and height."""

        def contributions(opening: Opening) -> Iterable[PatternRules]:
            yield PatternRules(
                frozenset((x, y, depth(x, y, opening.width, opening.height)) for x, y in opening.outline)
            )

        return cls(contributions)

    def iris(self) -> Pattern:
        """Cut the same central square from every layer of the arrangement."""

        def contributions(opening: Opening) -> Iterable[PatternRules]:
            center = opening.center
            if not center:
                msg = "Iris requires a centered 1x1 or 2x2 cutout."
                raise ValidationError(msg)
            layers = set[int]()
            for part in self.rules_for(opening):
                blocks = frozenset(cell for cell in part.door_blocks if cell[:2] not in center)
                layers.update(z for _, _, z in blocks)
                yield PatternRules(blocks, part.clear, part.contents, part.passage_outline)
            # Cutting a Funnel can remove its deepest layer entirely.
            yield PatternRules(clear=frozenset((x, y, z) for x, y in center for z in layers))

        return Pattern(contributions)

    def dual(self) -> Pattern:
        """Mirror an arrangement about its deepest occupied layer."""

        def contributions(opening: Opening) -> Iterable[PatternRules]:
            parts = tuple(self.rules_for(opening))
            middle = max(z for part in parts for _, _, z in part.door_blocks)

            def mirror(cells: frozenset[Cell]) -> frozenset[Cell]:
                return cells | frozenset((x, y, 2 * middle - z) for x, y, z in cells)

            for part in parts:
                yield PatternRules(mirror(part.door_blocks), mirror(part.clear), part.contents, part.passage_outline)

        return Pattern(contributions)

    def compose(self, *others: Pattern) -> Pattern:
        def contributions(opening: Opening) -> Iterable[PatternRules]:
            for part in (self, *others):
                yield from part.rules_for(opening)

        return Pattern(contributions)

    def template_for(self, opening: Opening, layout: HallwayLayout) -> DoorTemplate:
        parts = tuple(self.rules_for(opening))
        blocks = frozenset(cell for part in parts for cell in part.door_blocks)
        requirements = {CellRequirement(Phase.OPEN, cell, "air") for cell in blocks}
        requirements.update(CellRequirement(Phase.CLOSED, cell, "occupied") for cell in blocks)
        unresolved = set[Region]()
        defaults = set[CellRequirement]()
        missing_defaults = set[Region]()
        specified = set[Cell]()
        has_door_material = False
        for part in parts:
            requirements.update(CellRequirement(Phase.CLOSED, cell, "air") for cell in part.clear)
            for rule in part.contents:
                if rule.region == Region.DOOR_BLOCKS:
                    cells = blocks
                    has_door_material |= rule.phase == Phase.CLOSED
                else:
                    cells = layout.get(rule.region)
                if cells is None or (rule.region == Region.DOOR_BLOCKS and not blocks):
                    (missing_defaults if rule.hallway_default else unresolved).add(rule.region)
                    continue
                for cell in cells:
                    if rule.columns is None or (cell[0], cell[1]) in rule.columns:
                        target = defaults if rule.hallway_default else requirements
                        target.add(CellRequirement(rule.phase, cell, rule.material))
                        if rule.region == Region.DOOR_BLOCKS and rule.phase == Phase.CLOSED:
                            specified.add(cell)
        # A geometry-only query can recognize the arrangement before material classification.
        if has_door_material:
            requirements.update(CellRequirement(Phase.CLOSED, cell, "quartz_like") for cell in blocks - specified)
        # Explicit hallway contents (for example Carpet) replace the ordinary default there.
        explicit_contents = {(r.phase, r.cell) for r in requirements if r.material != "occupied"}
        defaults = {r for r in defaults if (r.phase, r.cell) not in explicit_contents}
        fits_opening = all(part.passage_outline is None or part.passage_outline == opening.outline for part in parts)
        return DoorTemplate(
            blocks,
            frozenset(requirements),
            frozenset(unresolved),
            fits_opening,
            frozenset(defaults),
            frozenset(missing_defaults),
        )

    def transformed(self, transform: FrameTransform) -> Pattern:
        def contributions(opening: Opening) -> Iterable[PatternRules]:
            if transform == FrameTransform.VERTICAL:
                source = Opening(
                    opening.height,
                    opening.width,
                    frozenset((y, opening.width - 1 - x) for x, y in opening.outline),
                    opening.depth,
                )
            elif transform == FrameTransform.REVERSED:
                source = Opening(
                    opening.width,
                    opening.height,
                    frozenset((opening.width - 1 - x, opening.height - 1 - y) for x, y in opening.outline),
                    opening.depth,
                )
            else:
                source = opening

            def point(x: int, y: int) -> Point:
                if transform == FrameTransform.VERTICAL:
                    return opening.width - 1 - y, x
                if transform == FrameTransform.REVERSED:
                    return opening.width - 1 - x, opening.height - 1 - y
                return x, y

            def cells(region: frozenset[Cell]) -> frozenset[Cell]:
                return frozenset(
                    (*point(x, y), -z if transform == FrameTransform.INVERTED else z) for x, y, z in region
                )

            for part in self.rules_for(source):
                yield PatternRules(
                    cells(part.door_blocks),
                    cells(part.clear),
                    tuple(
                        ContentRule(
                            rule.region,
                            rule.phase,
                            rule.material,
                            None if rule.columns is None else frozenset(point(x, y) for x, y in rule.columns),
                            rule.hallway_default,
                        )
                        for rule in part.contents
                    ),
                    None if part.passage_outline is None else frozenset(point(x, y) for x, y in part.passage_outline),
                )

        return Pattern(contributions)


class FrameTransform(StrEnum):
    VERTICAL = "vertical"
    REVERSED = "reversed"
    INVERTED = "inverted"


def _panel(opening: Opening) -> Iterable[PatternRules]:
    yield PatternRules(frozenset((x, y, 0) for x, y in opening.outline))


def _funnel(opening: Opening) -> Iterable[PatternRules]:
    yield PatternRules(
        frozenset((x, y, min(x, y, opening.width - 1 - x, opening.height - 1 - y)) for x, y in opening.outline)
    )


def _vortex(opening: Opening) -> Iterable[PatternRules]:
    n = opening.width
    depths: dict[Point, int] = {}
    # Visit all four arms at the same depth before stepping inward.
    for depth in range(n // 2):
        for column in range(n - 2 - depth):
            x, y = column, n - 1 - depth
            for _ in range(4):
                depths.setdefault((x, y), depth)
                x, y = y, n - 1 - x

    # The remaining square (even) or cross (odd) closes the center.
    for point in opening.outline:
        depths.setdefault(point, (n - 1) // 2)

    blocks = set[Cell]()
    for (x, y), front in depths.items():
        neighbors = ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1))
        # A step of one already seals the passage. Back larger steps
        # up to the layer immediately before the deeper neighbor.
        stop = max(front + 1, *(depths.get(p, front) for p in neighbors))
        blocks.update((x, y, z) for z in range(front, stop))
    yield PatternRules(frozenset(blocks))


def _perforated(opening: Opening, filled: Callable[[int, int], bool]) -> PatternRules:
    face = frozenset((x, y, 0) for x, y in opening.outline)
    blocks = frozenset(cell for cell in face if filled(cell[0], cell[1]))
    return PatternRules(blocks, face - blocks)


def _onion(opening: Opening) -> Iterable[PatternRules]:
    yield _perforated(opening, lambda x, y: x in (0, opening.width - 1) or y in (0, opening.height - 1))


def _sissy_bar(opening: Opening) -> Iterable[PatternRules]:
    yield _perforated(opening, lambda x, y: min(y, opening.height - 1 - y) % 2 == 1)


def _checkerboard(opening: Opening) -> Iterable[PatternRules]:
    yield _perforated(opening, lambda x, y: (x + opening.height - 1 - y) % 2 == 0)


def _full_checkerboard(opening: Opening) -> Iterable[PatternRules]:
    for face in _checkerboard(opening):
        yield PatternRules(
            face.door_blocks | frozenset((x, y, 1) for x, y, _ in face.clear),
            face.clear,
            (ContentRule(Region.DOOR_BLOCKS, Phase.CLOSED, "quartz_like"),),
        )


# Depth increases away from the viewer. x and y start at the bottom left.
PANEL = Pattern(_panel)
IRIS = PANEL.iris()
ONION = Pattern(_onion)
FUNNEL = Pattern(_funnel)
ASDJKE = Pattern.surface(lambda x, y, w, h: max(w - 1 - x, y) % 2)
CAVE = Pattern.surface(lambda x, y, w, h: min(x, w - 1 - x) + min(y, h - 1 - y))
CORNER = Pattern.surface(lambda x, y, w, h: max(w, h) - 1 - max(w - 1 - x, y))
DUAL_CAVE_CORNER = Pattern.surface(lambda x, y, w, h: min(x + y, w + h - 2 - x - y))
GOLD_PLAY_BUTTON = Pattern.surface(lambda x, y, w, h: int(1 <= x <= 3 and abs(y - 2) <= 3 - x))
VORTEX = Pattern(_vortex)
PITCH = Pattern.surface(lambda x, y, w, h: y)
BAR = Pattern.surface(lambda x, y, w, h: min(y, h - 1 - y))
WINDOWS = Pattern.surface(lambda x, y, w, h: 1 - x + y)
SISSY_BAR = Pattern(_sissy_bar)
CHECKERBOARD = Pattern(_checkerboard)
FULL_CHECKERBOARD = Pattern(_full_checkerboard)
VAULT = FUNNEL.dual()


def arrangements(opening: Opening) -> Iterable[tuple[str, int, Pattern]]:
    """Suggest placements in either direction along the hallway axis."""
    yield "flat", 0, PANEL
    w, h = opening.width, opening.height
    if len(opening.outline) != w * h:
        return
    if min(w, h) >= 3:
        yield "onion", 0, ONION
    if h >= 3:
        yield "sissy_bar", 0, SISSY_BAR
    if min(w, h) >= 2:
        yield "checkerboard", 0, CHECKERBOARD
        if w % 2 == h % 2 == 0:
            yield "checkerboard", 0, CHECKERBOARD.transformed(FrameTransform.VERTICAL)

    surfaces = dict[str, Pattern]()
    if min(w, h) >= 3:
        surfaces.update(stepped_funnel=FUNNEL, vault=VAULT, cave=CAVE)
    if min(w, h) >= 2:
        surfaces.update(
            asdjke=ASDJKE, corner=CORNER, dual_cave_corner=DUAL_CAVE_CORNER, full_checkerboard=FULL_CHECKERBOARD
        )
        if w % 2 == h % 2 == 0:
            alternate = FULL_CHECKERBOARD.transformed(FrameTransform.VERTICAL)
            yield "full_checkerboard", 1, alternate
            yield "full_checkerboard", -1, alternate.transformed(FrameTransform.INVERTED)
    if w == h == 2:
        surfaces["windows"] = WINDOWS
    if w == h == 5:
        surfaces["gold_play_button"] = GOLD_PLAY_BUTTON
    if w == h and w >= 4:
        surfaces["vortex"] = VORTEX
    if h >= 2:
        surfaces["pitch"] = PITCH
    if w >= 2:
        surfaces["yaw"] = PITCH.transformed(FrameTransform.VERTICAL)
    if h >= 3:
        surfaces["bar"] = BAR
    if w >= 3:
        surfaces["vertical_bar"] = BAR.transformed(FrameTransform.VERTICAL)
    for name, pattern in surfaces.items():
        yield name, 1, pattern
        if pattern is not VAULT:
            yield name, -1, pattern.transformed(FrameTransform.INVERTED)


def door_compositions(opening: Opening) -> Iterable[tuple[str, ContentRule]]:
    """Named closed-door material rules supported at this opening."""
    for name, material in (
        ("glass", "glass"),
        ("sand", "sand"),
        ("full_lamp", "redstone_lamp"),
        # Names a pattern only together with a TNT frame. See HallwayPatterns.for_door.
        ("tnt", "tnt"),
    ):
        yield name, ContentRule(Region.DOOR_BLOCKS, Phase.CLOSED, material)

    w, h = opening.width, opening.height
    if w % 2:
        stripe = frozenset((w // 2, y) for y in range(h))
        if stripe <= opening.outline and stripe != opening.outline:
            yield "glass_stripe", ContentRule(Region.DOOR_BLOCKS, Phase.CLOSED, "glass", stripe)

    if center := opening.center:
        for name, material in (
            ("center_glass", "glass"),
            ("redstone_block_center", "redstone_block"),
            ("lamp", "redstone_lamp"),
        ):
            yield name, ContentRule(Region.DOOR_BLOCKS, Phase.CLOSED, material, center)


class SeamlessCheck(StrEnum):
    CLOSED_FRONT_FACE = "closed_front_face"
    OPEN_HALLWAY = "open_hallway"
    CLOSED_HALLWAY = "closed_hallway"
    DURING_OPENING = "during_opening"
    DURING_CLOSING = "during_closing"


class SeamlessTier(StrEnum):
    QUART = "quart"
    SEMI = "semi"
    FULL = "full"
    SUPER = "super"

    @property
    def checks(self) -> tuple[SeamlessCheck, ...]:
        match self:
            case SeamlessTier.QUART:
                return (SeamlessCheck.CLOSED_FRONT_FACE,)
            case SeamlessTier.SEMI:
                return (*SeamlessTier.QUART.checks, SeamlessCheck.OPEN_HALLWAY)
            case SeamlessTier.FULL:
                return (*SeamlessTier.SEMI.checks, SeamlessCheck.CLOSED_HALLWAY)
            case SeamlessTier.SUPER:
                return (*SeamlessTier.FULL.checks, SeamlessCheck.DURING_OPENING, SeamlessCheck.DURING_CLOSING)

    def assess(
        self,
        match: TemplateMatch,
        observe: Callable[[Phase, Cell, str], bool | None],
        inspect: Callable[[SeamlessCheck, DoorTemplate], bool | None],
    ) -> bool | None:
        """Combine pattern evidence, applicable hallway defaults and visibility inspections.

        Inspectors need coverage of the entire requested view or transition to confirm it.
        """
        if match.contradicted or not match.template.fits_opening:
            return False
        unknown = bool(match.unknown or match.template.unresolved)
        if self in (SeamlessTier.SUPER, SeamlessTier.FULL):
            unknown |= bool(match.template.unresolved_defaults)
            for requirement in match.template.hallway_defaults:
                result = observe(requirement.phase, requirement.cell, requirement.material)
                if result is False:
                    return False
                unknown |= result is None
        for check in self.checks:
            result = inspect(check, match.template)
            if result is False:
                return False
            unknown |= result is None
        return None if unknown else True
