"""Approved builds and the tag facts records compare them by."""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal, localcontext
from fractions import Fraction
from functools import lru_cache

from squid.core.builds.domain.expansion import ExpansionFormulas
from squid.core.builds.domain.expansion_evaluation import ExpansionDiagnostic, NormalizedExpansion, PointStatus
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.domain.timing import TimingConvention
from squid.core.catalogue.domain.titles import TitleTag
from squid.core.errors import DataIntegrityError
from squid.core.i18n import tr
from squid.core.records.domain import Candidate, DoorCategory, ExtenderCategory
from squid.core.records.domain.door_comparison import EnteredConfiguration
from squid.core.records.domain.models import RecordTagRole
from squid.core.schematics.domain.flight import Flight
from squid.core.tags.domain.official import Expansion
from squid.core.tags.official import OFFICIAL_TAGS
from squid.core.versions.domain import Edition


@dataclass(frozen=True, slots=True)
class CandidateTag:
    """A tag value and the category limit a candidate can satisfy.

    `assigned_value` is the build's actual value. `category_value` overrides it
    for category titles: a build three blocks wide can enter an at-most-four-wide
    category while keeping its measured width of three.
    """

    id: int
    kind: RecordTagRole
    name: str
    restriction_type: str | None = None
    stable_key: str | None = None
    value_type: str = "none"
    assigned_value: Decimal | str | bool | None = None
    category_value: Decimal | str | bool | None = None
    record_operator: str | None = None
    render_template: str = "{name}"
    display_unit: str | None = None
    display_scale: Decimal = Decimal(1)
    translations: tuple[tuple[str, str], ...] = ()
    title_rank: int | None = None
    edition: Edition | None = None
    per_tile: bool = False
    """Whether it marks a door compared by one tile. All categories of such a door include one of these."""

    @property
    def category_name(self) -> str:
        """Render the category limit represented by this tag."""
        value = self.category_value if self.category_value is not None else self.assigned_value
        if value is None:
            return self.name
        if isinstance(value, Decimal):
            # A product has at most the sum of its operands' significant digits.
            with localcontext(prec=len(value.as_tuple().digits) + len(self.display_scale.as_tuple().digits)):
                value *= self.display_scale
        rendered_value = serialize_category_value(value)
        unit = self.display_unit or ""
        return self.render_template.format(name=self.name, value=rendered_value, unit=unit).strip()

    # Thousands of builds share a few dozen tags, which are small enough to keep.
    @lru_cache(maxsize=1024)  # noqa: B019
    def title_tag(self) -> TitleTag:
        """This tag as a category title term, worded by its category limit."""
        return TitleTag(
            self.category_name,
            self.id,
            self.stable_key or "",
            self.title_rank,
            tuple((locale, replace(self, name=label).category_name) for locale, label in self.translations),
        )


def door_category(
    size: str, orientation: str, types: Sequence[CandidateTag], restrictions: Sequence[CandidateTag]
) -> DoorCategory:
    """Sort a door category's tags into the parts of its title."""

    def terms(kind: str) -> tuple[TitleTag, ...]:
        return tuple(tag.title_tag() for tag in restrictions if tag.restriction_type == kind)

    return DoorCategory(
        size=size,
        orientation=orientation,
        types=tuple(tag.title_tag() for tag in types),
        wiring_restrictions=terms("wiring-placement"),
        animated_restrictions=terms("animated"),
        component_restrictions=terms("component"),
        miscellaneous_restrictions=terms("miscellaneous"),
    )


@dataclass(frozen=True, slots=True)
class CandidateBuild:
    """An approved build plus the facts needed to derive its categories."""

    kind: BuildKind
    candidate: Candidate
    version_ids: frozenset[int]
    restrictions: tuple[CandidateTag, ...]
    types: tuple[CandidateTag, ...]
    door: DoorCategory | None = None
    extender: ExtenderCategory | None = None
    formulas: ExpansionFormulas | None = None
    door_opening: tuple[int, int, int] | None = None
    editions: frozenset[Edition] = frozenset({"Java"})
    timing_convention: TimingConvention | None = None
    paces: tuple[tuple[Flight, Fraction], ...] = ()
    """A flying machine's pace in each category it enters, as `Flight.paces` gives them."""

    @property
    def per_tile(self) -> bool:
        """Whether the opening and volume are one tile's, so it never meets doors of one size."""
        return any(tag.per_tile for tag in self.restrictions)

    @property
    def has_restriction_values(self) -> bool:
        return any(tag.assigned_value is not None for tag in self.restrictions)

    def configurations_at(self, opening: tuple[int, int, int], *, first_id: int = 0) -> Iterator[EnteredConfiguration]:
        """Yield point evidence with consecutive IDs, including unresolved variant claims."""
        build = self.candidate
        if self.formulas is None:
            if self.door_opening == opening:
                yield EnteredConfiguration(
                    None,
                    PointStatus.SUPPORTED,
                    id=first_id,
                    build_id=build.build_id,
                    volume=build.fixed_volume,
                    minimum_volume=build.minimum_volume,
                    timing_variants=tuple(variant.values for variant in build.timing_variants),
                    completion_at=build.completion_at,
                )
            return

        point = NormalizedExpansion.from_source(self.formulas).evaluate(opening)
        if not point.configurations:
            yield EnteredConfiguration(
                None, PointStatus.UNMAPPED, id=first_id, build_id=build.build_id, diagnostics=point.diagnostics
            )
        for id_, configuration in enumerate(point.configurations, first_id):
            assert configuration.variant_index is not None
            variant = self.formulas.branches[configuration.variant_index]
            date = min((c.completed_at for c in variant.completions if c.opening == opening), default=None)
            diagnostics = point.diagnostics + configuration.diagnostics
            if date is None:
                diagnostics += (
                    ExpansionDiagnostic(
                        f"branches[{configuration.variant_index}].completion_time",
                        "unverified_completion",
                        "No verified completion date for this configuration.",
                    ),
                )
            yield EnteredConfiguration(
                configuration.variant_index,
                configuration.membership,
                id=id_,
                build_id=build.build_id,
                parameters=configuration.parameters,
                volume=configuration.volume,
                timing_variants=tuple(
                    TimingConvention.newest_door_timings(values, self.timing_convention)
                    for values in configuration.timing_variants
                ),
                completion_at=date,
                diagnostics=diagnostics,
            )

    def for_edition(self, edition: Edition) -> CandidateBuild:
        """Keep only the tag predicates and pattern names available in this edition."""
        restrictions = tuple(tag for tag in self.restrictions if tag.edition in (None, edition))
        types = tuple(tag for tag in self.types if tag.edition in (None, edition))
        candidate = self.candidate
        expansion_keys = (
            OFFICIAL_TAGS.expansion_keys
            if self.kind is BuildKind.DOOR
            else {OFFICIAL_TAGS.expansion(Expansion.EXPANDABLE).key}
        )
        if any(tag.stable_key in expansion_keys and tag.edition == edition for tag in restrictions):
            candidate = replace(candidate, fixed_volume=None, minimum_volume=None)
        if types == self.types and restrictions == self.restrictions and candidate == self.candidate:
            return self
        names = tuple(tag.title_tag() for tag in types)
        return replace(
            self,
            types=types,
            restrictions=restrictions,
            candidate=candidate,
            door=replace(self.door, types=names) if self.door and types != self.types else self.door,
            extender=replace(self.extender, types=names) if self.extender and types != self.types else self.extender,
        )


def serialize_category_value(value: Decimal | str | bool | None) -> str:
    if isinstance(value, Decimal):
        # normalize() rounds to the active decimal context and can merge distinct limits.
        if not value:
            return "0"
        text = format(value, "f")
        return text.rstrip("0").rstrip(".") if "." in text else text
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, str):
        return value
    msg = tr(
        t"records-parameterized-record-restriction = Parameterized record restriction is missing a category value."
    )
    raise DataIntegrityError(msg)
