"""Shortcuts that plan part of a scope must match planning all of it.

Publishing only affected categories must match recomputing everything. The test keeps an in-memory publication: the outcome of each live record and the
members of each live category, as the repository stores them. Random build
edits are applied one at a time through the affected-set path, and after each
the publication must equal a full recompute from nothing. Release groups mix
limits, restrictions, sizes, versions and families, the cases where a
change reaches categories without the changed build.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import Mock

import anyio
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from squid.core.builds.domain.expansion import ExpansionFormulas, ExpansionParameter, ExpansionVariant
from squid.core.builds.domain.models import BuildKind
from squid.core.records.application import RecordComputationService
from squid.core.records.application.candidates import CandidateBuild, CandidateTag
from squid.core.records.application.computation.affected import unheld_groups
from squid.core.records.application.computation.batch import ComputationBatch
from squid.core.records.application.computation.brackets import CategoryMembers, EditionBuilds, ScopePool
from squid.core.records.application.computation.snapshots import LiveGroup, PriorPublication, RecordSnapshot
from squid.core.records.domain import Candidate, DoorCategory, RecordCriterion, TimingVariant
from squid.core.records.domain.categories import CategoryIdentity, ScopedCategory
from squid.core.records.domain.models import RecordTagRole
from tests.support.database import TEST_WORKER

_PIN = 2
_TYPE = CandidateTag(id=20, kind=RecordTagRole.PATTERN, name="Regular")
_FLUSH = CandidateTag(id=1, kind=RecordTagRole.RESTRICTION, name="Flush", restriction_type="wiring-placement")
_SILENT = CandidateTag(id=2, kind=RecordTagRole.RESTRICTION, name="Silent", restriction_type="miscellaneous")
_FAMILY = ExpansionFormulas(
    parameters=(
        ExpansionParameter(name="n", minimum=2, maximum_kind="unbounded", initial_steps=(), repeating_steps=(1,)),
    ),
    branches=(ExpansionVariant(opening_width="n", opening_height="2", opening_depth="1", volume="5n"),),
)


def _width(value: int) -> CandidateTag:
    return CandidateTag(
        id=7,
        kind=RecordTagRole.RESTRICTION,
        name="Width",
        restriction_type="miscellaneous",
        value_type="numeric",
        assigned_value=Decimal(value),
        record_operator="at_most",
    )


@st.composite
def _builds(draw: st.DrawFn, build_id: int) -> CandidateBuild:
    family = draw(st.booleans()) and draw(st.booleans())
    width = draw(st.sampled_from((2, 3, 4)))
    restrictions = tuple(
        tag
        for tag, present in (
            (_FLUSH, draw(st.booleans())),
            (_SILENT, draw(st.booleans())),
            (_width(draw(st.sampled_from((2, 3, 4)))), draw(st.booleans())),
        )
        if present
    )
    versions = frozenset(draw(st.sets(st.sampled_from((1, 2)), max_size=2)))
    door = DoorCategory(
        wiring_restrictions=(),
        animated_restrictions=(),
        size="variable" if family else f"{width}x2",
        types=(),
        orientation="Door",
    )
    if family:
        return CandidateBuild(
            kind=BuildKind.DOOR,
            candidate=Candidate(build_id),
            version_ids=versions,
            restrictions=restrictions,
            types=(_TYPE,),
            door=door,
            formulas=_FAMILY,
        )
    day = draw(st.none() | st.integers(1, 5))
    return CandidateBuild(
        kind=BuildKind.DOOR,
        candidate=Candidate(
            build_id,
            completion_at=None if day is None else datetime(2020, 1, day, tzinfo=UTC),
            fixed_volume=draw(st.none() | st.integers(8, 14)),
            timing_variants=(TimingVariant((draw(st.none() | st.integers(1, 4)), None, None, None, None, None)),),
        ),
        version_ids=versions,
        restrictions=restrictions,
        types=(_TYPE,),
        door=door,
        door_opening=(width, 2, 1),
    )


@dataclass
class _Publication:
    """What the repository would store: live record contents and live category members."""

    records: dict[tuple[int | None, CategoryIdentity, RecordCriterion], object] = field(default_factory=dict)
    members: dict[ScopedCategory, frozenset[int]] = field(default_factory=dict)

    def prior(self, changed: frozenset[int], sources: Sequence[CandidateBuild]) -> PriorPublication:
        groups = tuple(
            LiveGroup(
                key.edition,
                key.shape,
                frozenset((tag_id, value) for tag_id, _, value in key.restriction_values),
                frozenset({version_id}),
                (position,),
            )
            for position, (version_id, key) in enumerate(self.members)
        )
        unheld = {position for group in unheld_groups(groups, sources) for position in group.category_ids}
        return PriorPublication(
            live=frozenset(category for position, category in enumerate(self.members) if position in unheld),
            live_groups=groups,
            memberships={
                build_id: frozenset(category for category, ids in self.members.items() if build_id in ids)
                for build_id in changed
            },
        )

    def apply(self, batch: ComputationBatch) -> None:
        for category in batch.affected_categories:
            self.members.pop(category, None)
            for key in [key for key in self.records if key[:2] == category]:
                del self.records[key]
        for record in batch.records:
            category = (record.version_id, record.category.identity)
            assert category in batch.affected_categories
            self.records[(*category, record.criterion)] = (record.ranking, record.frontier, record.title)
            self.members[category] = frozenset(candidate.build_id for candidate in record.category.candidates)


def _snapshot(sources: dict[int, CandidateBuild], **changes: object) -> RecordSnapshot:
    snapshot = RecordSnapshot(
        rules_revision_id=1,
        kind=BuildKind.DOOR,
        version_ids=(None, _PIN),
        sources=tuple(sources[build_id] for build_id in sorted(sources)),
        requested=(),
        captured_at=datetime(2026, 1, 1, tzinfo=UTC),
        full=True,
    )
    return replace(snapshot, **changes)  # type: ignore[arg-type]


def _computation() -> RecordComputationService:
    """A service for its pure planning and computation, which never opens a unit of work."""
    return RecordComputationService(
        uow_factory=Mock(), compute_limiter=anyio.CapacityLimiter(1), actor=TEST_WORKER.effective
    )


def _published(computation: RecordComputationService, sources: dict[int, CandidateBuild]) -> _Publication:
    publication = _Publication()
    publication.apply(computation.compute_snapshot(_snapshot(sources)))
    return publication


@settings(max_examples=20, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.data())
def test_incremental_publication_matches_a_full_recompute(data: st.DataObject) -> None:
    computation = _computation()
    count = data.draw(st.integers(1, 5), label="release_group")
    sources = {build_id: data.draw(_builds(build_id), label=f"build {build_id}") for build_id in range(1, count + 1)}
    publication = _published(computation, sources)

    for step in range(data.draw(st.integers(1, 6), label="edits")):
        build_id = data.draw(st.integers(1, count + 1), label=f"edit {step}")
        if build_id in sources and data.draw(st.booleans(), label=f"delete {step}"):
            del sources[build_id]
        else:
            sources[build_id] = data.draw(_builds(build_id), label=f"replacement {step}")
            count = max(count, build_id)
        changed = frozenset({build_id})
        batch = computation.compute_snapshot(
            _snapshot(
                sources, full=False, changed_builds=changed, prior=publication.prior(changed, tuple(sources.values()))
            )
        )
        publication.apply(batch)

        expected = _published(computation, sources)
        assert publication.records == expected.records
        assert publication.members == expected.members


@settings(max_examples=20, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.data())
def test_one_builds_categories_match_the_full_scope(data: st.DataObject) -> None:
    planner = _computation().planner
    count = data.draw(st.integers(1, 6), label="release_group")
    sources = {build_id: data.draw(_builds(build_id), label=f"build {build_id}") for build_id in range(1, count + 1)}
    snapshot = _snapshot(sources)

    def categories(pool: ScopePool) -> dict[CategoryIdentity, CategoryMembers]:
        return {k: m for base in pool.sizes for k, m in pool.categories_at(base, max_size=8).items()}

    eager = categories(EditionBuilds(snapshot.sources, "Java").scope(None))
    if eager and data.draw(st.booleans(), label="request"):
        snapshot = replace(snapshot, requested=(data.draw(st.sampled_from(sorted(eager)), label="requested"),))
    for version_id in snapshot.version_ids:
        pool = EditionBuilds(snapshot.sources, "Java", snapshot.requested).scope(version_id)
        full = categories(pool)
        assert all(pool.find(key, max_size=8) == full.get(key) for key in eager)
        for build_id in sources:
            expected = {
                k: planner.make_category(m, requested=k in snapshot.requested)
                for k, m in full.items()
                if any(build.candidate.build_id == build_id for build in m.builds)
            }
            assert planner.build_categories(pool, build_id) == expected
