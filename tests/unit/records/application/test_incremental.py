"""Shortcuts that plan part of a scope must match planning all of it.

Publishing only affected categories must match recomputing everything. The test keeps an in-memory publication: the outcome of each live record and the
members of each live category, as the repository stores them. Random build
edits are applied one at a time through the affected-set path, and after each
the publication must equal a full recompute from nothing. Populations mix
thresholds, restrictions, sizes, versions and families, the cases where a
change reaches categories without the changed build.
"""

from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import Mock

import anyio
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from squid.core.builds.domain.expansion import DoorParameterization, ExpansionBranch, ExpansionParameter
from squid.core.records.application import RecordComputationService
from squid.core.records.application.candidates import CandidateBuild, CandidateTag
from squid.core.records.application.computation.batch import ComputationBatch
from squid.core.records.application.computation.snapshots import PriorPublication, RecordSnapshot
from squid.core.records.domain import BuildKind, Candidate, DoorCategory, RecordCriterion, TimingVariant
from squid.core.records.domain.categories import CategoryIdentity, DoorShape, ScopedCategory
from squid.core.records.domain.models import RecordTagRole
from tests.support.database import TEST_WORKER

_PIN = 2
_TYPE = CandidateTag(id=20, kind=RecordTagRole.PATTERN, name="Regular")
_FLUSH = CandidateTag(id=1, kind=RecordTagRole.RESTRICTION, name="Flush", restriction_type="wiring-placement")
_SILENT = CandidateTag(id=2, kind=RecordTagRole.RESTRICTION, name="Silent", restriction_type="miscellaneous")
_FAMILY = DoorParameterization(
    parameters=(
        ExpansionParameter(name="n", minimum=2, maximum_kind="unbounded", initial_steps=(), repeating_steps=(1,)),
    ),
    branches=(ExpansionBranch(opening_width="n", opening_height="2", opening_depth="1", volume="5n"),),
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
            parameterization=_FAMILY,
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

    def prior(self, changed: frozenset[int]) -> PriorPublication:
        return PriorPublication(
            live=frozenset(self.members),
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
            self.records[(*category, record.criterion)] = (record.resolution, record.frontier, record.title)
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


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.data())
def test_incremental_publication_matches_a_full_recompute(data: st.DataObject) -> None:
    computation = _computation()
    count = data.draw(st.integers(1, 5), label="population")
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
            _snapshot(sources, full=False, changed_builds=changed, prior=publication.prior(changed))
        )
        publication.apply(batch)

        expected = _published(computation, sources)
        assert publication.records == expected.records
        assert publication.members == expected.members


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.data())
def test_one_builds_categories_match_the_full_scope(data: st.DataObject) -> None:
    planner = _computation().planner
    count = data.draw(st.integers(1, 6), label="population")
    sources = {build_id: data.draw(_builds(build_id), label=f"build {build_id}") for build_id in range(1, count + 1)}
    snapshot = _snapshot(sources)
    eager = planner.scope_categories(snapshot, None, "Java").categories
    if eager and data.draw(st.booleans(), label="request"):
        snapshot = replace(snapshot, requested=(data.draw(st.sampled_from(sorted(eager)), label="requested"),))
    for version_id in snapshot.version_ids:
        full = planner.scope_categories(snapshot, version_id, "Java").categories
        pool = planner.pool(snapshot, version_id, "Java")
        for build_id in sources:
            expected = {k: c for k, c in full.items() if any(m.build_id == build_id for m in c.candidates)}
            assert planner.build_categories(pool, build_id) == expected


def test_a_new_threshold_reaches_categories_without_the_changed_build() -> None:
    computation = _computation()
    flush_door = CandidateBuild(
        kind=BuildKind.DOOR,
        candidate=Candidate(1, fixed_volume=10),
        version_ids=frozenset(),
        restrictions=(_FLUSH, _width(2)),
        types=(_TYPE,),
        door=DoorCategory(wiring_restrictions=(), animated_restrictions=(), size="2x2", types=(), orientation="Door"),
        door_opening=(2, 2, 1),
    )
    sources = {1: flush_door}
    publication = _published(computation, sources)
    # Build 2 is not flush, but its width creates "width at most 3" categories,
    # including the flush one that only build 1 belongs to.
    sources[2] = replace(flush_door, candidate=Candidate(2, fixed_volume=12), restrictions=(_width(3),))
    batch = computation.compute_snapshot(
        _snapshot(sources, full=False, changed_builds=frozenset({2}), prior=publication.prior(frozenset({2})))
    )
    keys = {key for version_id, key in batch.affected_categories if version_id is None}
    assert CategoryIdentity(DoorShape("2x2", "Door", (20,)), (1, 7), ((7, "at_most", "3"),)) in keys


def test_reclassifying_a_java_door_plans_both_openings() -> None:
    service = _computation()
    original = CandidateBuild(
        BuildKind.DOOR,
        Candidate(1, fixed_volume=24),
        frozenset({_PIN}),
        (),
        (),
        door=DoorCategory((), (), "3x3", (), "Door"),
        door_opening=(3, 3, 1),
    )
    corrected = replace(original, door=DoorCategory((), (), "4x4", (), "Door"), door_opening=(4, 4, 1))
    publication = _published(service, {1: original})
    changed = frozenset({1})
    snapshot = _snapshot({1: corrected}, changed_builds=changed, full=False, prior=publication.prior(changed))

    old_key = CategoryIdentity(DoorShape("3x3", "Door"))
    new_key = CategoryIdentity(DoorShape("4x4", "Door"))
    assert service.planner.plan(snapshot, "Java").keys == {old_key, new_key}
    assert not service.planner.plan(snapshot, "Bedrock").keys
    batch = service.compute_snapshot(snapshot)
    assert batch.affected_categories == {(version, key) for version in (None, _PIN) for key in (old_key, new_key)}
    assert {(record.version_id, record.category.identity) for record in batch.records} == {
        (None, new_key),
        (_PIN, new_key),
    }
    publication.apply(batch)
    assert publication == _published(service, {1: corrected})
