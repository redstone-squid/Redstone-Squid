"""Plan catalogue records and regional door computation for one edition."""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, replace

from squid.core.catalogue.domain import TitleTag
from squid.core.catalogue.domain.titles import TitleSection, TitleToken
from squid.core.errors import DataIntegrityError
from squid.core.records.application.computation.affected import ScopeCategories, Threshold
from squid.core.records.application.computation.progress import record_rebuild_checkpoint
from squid.core.records.application.computation.snapshots import RecordSnapshot
from squid.core.records.application.doors.categories import family_at_category
from squid.core.records.application.models import (
    CandidateBuild,
    CandidateTag,
    CategoryCandidates,
    ScopedCategory,
)
from squid.core.records.application.restrictions import (
    matching_restrictions,
    observed_thresholds,
    restriction_choice_groups,
    restriction_combinations,
    restriction_values,
    serialize_category_value,
)
from squid.core.records.domain import (
    BuildKind,
    DoorCategory,
    ExtenderCategory,
    TitleFormatter,
)
from squid.core.records.domain.categories import CategoryIdentity, DoorShape, ExtenderShape
from squid.core.records.domain.models import MaterializationSource
from squid.core.versions.domain import Edition
from squid_i18n import md_tr


@dataclass(frozen=True, slots=True)
class EditionRecordPlan:
    """Work for one edition. Affected categories without candidates can retire."""

    edition: Edition
    snapshot: RecordSnapshot
    affected_categories: frozenset[ScopedCategory]
    categories_to_rank: tuple[tuple[int | None, CategoryCandidates], ...]
    expected_changes: frozenset[ScopedCategory] | None
    refresh_door_regions: bool


class RecordPlanner:
    def __init__(self, formatter: TitleFormatter, category_limit: int) -> None:
        self._formatter = formatter
        self.category_limit = category_limit

    def plan(self, inputs: RecordSnapshot, edition: Edition) -> EditionRecordPlan:
        snapshot = inputs.for_edition(edition)
        prior = snapshot.prior
        affected: set[ScopedCategory] = set()
        expected: set[ScopedCategory] = set()
        ranked: list[tuple[int | None, CategoryCandidates]] = []
        for version_id in snapshot.version_ids:
            record_rebuild_checkpoint("planning categories")
            scope = self.scope_categories(snapshot, version_id, edition)
            targets = {key for version, key in snapshot.targets if version == version_id}
            if snapshot.full:
                keys = scope.categories.keys() | {key for version, key in prior.live if version == version_id}
            else:
                keys = scope.affected(snapshot.changed_builds, prior) | targets
            if snapshot.expected_builds is not None:
                expected.update((version_id, key) for key in scope.affected(snapshot.expected_builds, prior) | targets)
            affected.update((version_id, key) for key in keys)
            ranked.extend((version_id, scope.categories[key]) for key in sorted(keys) if key in scope.categories)
        if snapshot.full:
            affected.update(prior.live)
        return EditionRecordPlan(
            edition=edition,
            snapshot=snapshot,
            affected_categories=frozenset(affected),
            categories_to_rank=tuple(ranked),
            expected_changes=None if snapshot.expected_builds is None else frozenset(expected),
            refresh_door_regions=snapshot.kind is BuildKind.DOOR and (snapshot.full or bool(snapshot.changed_builds)),
        )

    def scope_categories(self, snapshot: RecordSnapshot, version_id: int | None, edition: Edition) -> ScopeCategories:
        """Find every category and its members in one version scope, without resolving records."""
        scoped = tuple(c for c in snapshot.sources if version_id is None or version_id in c.version_ids)
        # Only observed fixed openings seed eager categories. Explicit requests
        # add individual openings; a family's measured example never seeds one.
        fixed = tuple(c for c in scoped if c.parameterization is None)
        fixed_categories = {c.candidate.build_id: _identity(c, edition) for c in fixed}
        requested_bases = frozenset(identity.without_restrictions() for identity in snapshot.requested)
        concrete = set(fixed_categories.values()) | requested_bases
        projected = tuple(
            projection
            for candidate in scoped
            if candidate.parameterization is not None
            for identity in sorted(concrete, key=lambda category: category.key)
            if (projection := family_at_category(candidate, identity, competing_only=True)) is not None
        )
        contributors = (*fixed, *projected)
        categories = self._eager_categories(contributors, edition)
        for identity in snapshot.requested:
            category = self.requested_category(identity, scoped, competing_only=True)
            if category is not None:
                categories[identity.key] = category
        thresholds: dict[int, frozenset[Threshold]] = {}
        for source in contributors:
            values = frozenset(
                (tag.id, serialize_category_value(tag.assigned_value))
                for tag in source.restrictions
                if tag.assigned_value is not None and tag.record_operator is not None
            )
            if values:
                build_id = source.candidate.build_id
                thresholds[build_id] = thresholds.get(build_id, frozenset()) | values
        return ScopeCategories(
            version_id=version_id,
            categories=categories,
            thresholds=thresholds,
            fixed_categories=fixed_categories,
            requested_bases=requested_bases,
        )

    def _eager_categories(
        self,
        candidates: Sequence[CandidateBuild],
        edition: Edition,
    ) -> dict[str, CategoryCandidates]:
        """Generate categories from observed restrictions, bounded by category_limit.

        A build can compete in several categories, including the unrestricted one.
        The limit bounds combinations generated here; explicitly requested exact
        categories are added separately so the limit does not hide those results.
        """
        grouped: dict[str, list[tuple[CandidateBuild, tuple[CandidateTag, ...]]]] = defaultdict(list)
        thresholds = observed_thresholds(candidates)
        for source in candidates:
            choices = restriction_choice_groups(source, thresholds)
            for selected in restriction_combinations(choices, max_size=self.category_limit):
                identity = _identity(source, edition, selected)
                grouped[identity.key].append((source, selected))
        return {
            key: self._make_category(items, edition, source=MaterializationSource.EAGER)
            for key, items in grouped.items()
        }

    def requested_category(
        self,
        identity: CategoryIdentity,
        candidates: Sequence[CandidateBuild],
        *,
        competing_only: bool = False,
    ) -> CategoryCandidates | None:
        """Build the category for one requested exact category, or None if no candidate qualifies.

        With competing_only, families proven absent from the category's opening do
        not qualify; see family_at_category.
        """
        items: list[tuple[CandidateBuild, tuple[CandidateTag, ...]]] = []
        requested_values = {tag_id: (operator, value) for tag_id, operator, value in identity.restriction_values}
        unrestricted = identity.without_restrictions()
        for source in candidates:
            if identity.edition not in source.editions:
                continue
            source = source.for_edition(identity.edition)
            if source.parameterization is not None:
                projected = family_at_category(source, identity, competing_only=competing_only)
                if projected is None:
                    continue
                source = projected
            if _identity(source, edition=identity.edition) == unrestricted:
                selected = matching_restrictions(
                    {tag.id: tag for tag in source.restrictions}, identity.restriction_ids, requested_values
                )
                if selected is not None:
                    items.append((source, selected))
        return (
            self._make_category(items, identity.edition, source=MaterializationSource.PUBLIC_LOOKUP) if items else None
        )

    def _make_category(
        self,
        items: Sequence[tuple[CandidateBuild, tuple[CandidateTag, ...]]],
        edition: Edition,
        *,
        source: MaterializationSource,
    ) -> CategoryCandidates:
        first, restrictions = items[0]
        category = _category_with_restrictions(first, restrictions)
        tags = tuple(sorted((*first.types, *restrictions), key=lambda tag: (tag.kind, tag.id)))
        category = replace(
            category,
            tags=tuple(
                TitleTag(
                    tag.restriction_type or "pattern",
                    tag.category_name,
                    tag.id,
                    tag.title_rank,
                    tuple((locale, replace(tag, name=label).category_name) for locale, label in tag.translations),
                )
                for tag in tags
            ),
        )
        category_text = (
            self._formatter.format_door(category)
            if isinstance(category, DoorCategory)
            else self._formatter.format_extender(category)
        )
        if edition == "Bedrock":
            category_text = replace(
                category_text,
                subtitle_tokens=(*category_text.subtitle_tokens, TitleToken("Bedrock", TitleSection.MISCELLANEOUS)),
            )
        identity = _identity(first, edition, restrictions)
        dimensions: tuple[int, ...] = ()
        if isinstance(category, DoorCategory):
            axes = category.size.split("x")
            if len(axes) in (2, 3) and all(axis.isdecimal() for axis in axes):
                dimensions = tuple(map(int, axes))
        elif category.length is not None:
            dimensions = (category.length,)
        return CategoryCandidates(
            identity=identity,
            tags=tags,
            category_text=category_text,
            candidates=tuple(item[0].candidate for item in items),
            dimensions=dimensions,
            source=source,
        )


def _identity(source: CandidateBuild, edition: Edition, restrictions: Sequence[CandidateTag] = ()) -> CategoryIdentity:
    type_ids = tuple(sorted(tag.id for tag in source.types))
    if source.door is not None:
        shape = DoorShape(source.door.size, source.door.orientation, type_ids)
    elif source.extender is not None:
        extender = source.extender
        shape = ExtenderShape(
            extender.length, extender.orientation, type_ids, () if type_ids else tuple(extender.types)
        )
    else:
        build_id = source.candidate.build_id
        raise DataIntegrityError(
            md_tr(
                t"records-candidate-no-typed = Candidate {build_id!s} has no typed category facts.",
            )
        )
    return CategoryIdentity(
        shape, tuple(sorted(tag.id for tag in restrictions)), restriction_values(restrictions), edition
    )


def _category_with_restrictions(
    source: CandidateBuild,
    restrictions: Sequence[CandidateTag],
) -> DoorCategory | ExtenderCategory:
    wiring = tuple(tag.category_name for tag in restrictions if tag.restriction_type == "wiring-placement")
    animated = tuple(tag.category_name for tag in restrictions if tag.restriction_type == "animated")
    components = tuple(tag.category_name for tag in restrictions if tag.restriction_type == "component")
    miscellaneous = tuple(tag.category_name for tag in restrictions if tag.restriction_type == "miscellaneous")
    if source.door is not None:
        return replace(
            source.door,
            record_opening=True,
            wiring_restrictions=wiring,
            animated_restrictions=animated,
            component_restrictions=components,
            miscellaneous_restrictions=miscellaneous,
        )
    if source.extender is not None:
        return replace(
            source.extender,
            wiring_restrictions=wiring,
            component_restrictions=components,
            miscellaneous_restrictions=miscellaneous,
        )
    build_id = source.candidate.build_id
    raise DataIntegrityError(
        md_tr(
            t"records-candidate-no-typed = Candidate {build_id!s} has no typed category facts.",
        )
    )
