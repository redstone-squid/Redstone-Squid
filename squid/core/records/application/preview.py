"""Compare one proposed candidate with the approved release group at a point in time."""

import asyncio
from collections.abc import Awaitable, Callable, Collection, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import TYPE_CHECKING, Literal, Protocol, Self
from uuid import UUID

from squid.core.builds.application.durations import TICKS_PER_SECOND
from squid.core.builds.application.queries import BuildQueries, PublicBuildSummary
from squid.core.builds.domain.models import BuildKind, PublicBuildStatus
from squid.core.catalogue.domain.titles import CatalogueName
from squid.core.errors import JSONValue
from squid.core.records.application.candidates import CandidateBuild
from squid.core.records.application.computation.results import ComputedRecordResult
from squid.core.records.application.computation.snapshots import RecordSnapshot
from squid.core.records.application.frontier_impact import FrontierImpact
from squid.core.records.application.measurements import metric_snapshot
from squid.core.records.application.metrics import snapshot_values
from squid.core.records.domain import RecordCriterion, RecordFact
from squid.core.records.domain.categories import CategoryIdentity
from squid.core.records.domain.frontier import FrontierPoint
from squid.core.records.domain.models import RecordRelease, timing_methods
from squid.core.unit_of_work import UnitOfWork, UnitOfWorkFactory
from squid.core.versions.domain import Edition
from squid.core.voting.domain import BuildEditVoteTarget, BuildVoteTarget, VoteSessionSnapshot

if TYPE_CHECKING:
    from squid.core.auth.application.viewer import ViewerQueries
    from squid.core.records.application.computation import RecordComputationService
    from squid.core.submissions.application.drafts import StoredDraft, SubmissionDraftService
    from squid.core.submissions.application.reviews import SubmissionDetail


@dataclass(frozen=True)
class MetricDelta:
    metric: str
    unit: str
    candidate: int | float | str
    holder: int | float | str
    difference: float


@dataclass(frozen=True)
class PreviewHolder:
    build_id: int
    catalogue_name: CatalogueName | None
    given_name: str | None
    deltas: tuple[MetricDelta, ...]
    status: PublicBuildStatus = PublicBuildStatus.UNKNOWN
    details_need_verification: bool | None = None


type PreviewOutcome = Literal["holds", "shares", "ties_later", "loses", "undecided"]


@dataclass(frozen=True)
class PreviewRecord:
    """A build's result for one record, at all-time (`release` None) or at one release.

    `record_id` is the title's, or None when the title has never been published. In a
    preview of an edit, `previous_outcome` is the build's result before the edit, or None
    when the build is not in this record yet. `missing` has the build's own absent facts that
    leave it undecided; like publication, a missing fact of another build does not.

    A frontier has many holders, most of them far from the build. It fills `frontier` instead of
    comparing them all, and `current_holders` names only the builds mentioned there, without deltas.
    """

    record_id: int | None
    edition: Edition
    catalogue_name: CatalogueName
    criterion: RecordCriterion
    release: RecordRelease | None
    outcome: PreviewOutcome
    missing: tuple[RecordFact, ...]
    current_holders: tuple[PreviewHolder, ...]
    frontier: FrontierImpact | None = None
    previous_outcome: PreviewOutcome | None = None

    def after_edit(self, before: PreviewRecord | None) -> Self | None:
        """This result with the one before the edit, or None if the edit changes neither outcome nor frontier points."""
        if before is None:
            return self
        frontier = self.frontier
        if frontier is not None and before.frontier is not None and frontier.moved_from(before.frontier):
            frontier = replace(frontier, previous=before.frontier.points)
        elif self.outcome == before.outcome:
            return None
        return replace(self, frontier=frontier, previous_outcome=before.outcome)


@dataclass(frozen=True)
class RecordPreview:
    revision: int | None
    evaluated_at: datetime
    missing_fields: tuple[str, ...]
    records: tuple[PreviewRecord, ...]
    catalogue_name: CatalogueName | None = None
    """The build's name as its answers stand, or None when there is no build to name yet."""
    compared: bool = False
    """Whether this previews an edit against the build as it stands, filling `previous_outcome`."""
    left: tuple[PreviewRecord, ...] = ()
    """When compared, the records the build would give up by leaving their category, at their current result."""


_FACT_METRICS = {
    RecordFact.COMPLETION_AT: "completion_at",
    RecordFact.FIXED_VOLUME: "volume",
    RecordFact.OPENING: "opening_time",
    RecordFact.OPENING_VISIBLE: "visible_opening_time",
    RecordFact.CLOSING: "closing_time",
    RecordFact.CLOSING_VISIBLE: "visible_closing_time",
    RecordFact.OPENING_RESET: "opening_reset_time",
    RecordFact.CLOSING_RESET: "closing_reset_time",
    RecordFact.EXTENSION: "extension_time",
    RecordFact.RETRACTION: "retraction_time",
    RecordFact.EXTENSION_RESET: "extension_reset_time",
    RecordFact.RETRACTION_RESET: "retraction_reset_time",
    RecordFact.SPEED: "speed",
}


type RecordKey = tuple[CategoryIdentity, RecordCriterion]
type PreviewRow = tuple[RecordKey, PreviewRecord]

# A build that takes one of the titles on the right normally takes the one on the left too.
_SETTLED_BY = {
    RecordCriterion.FASTEST_SMALLEST: {RecordCriterion.SMALLEST},
    RecordCriterion.SMALLEST_FASTEST: {RecordCriterion.FASTEST},
    RecordCriterion.FRONTIER: {
        RecordCriterion.SMALLEST,
        RecordCriterion.FASTEST,
        RecordCriterion.FASTEST_SMALLEST,
        RecordCriterion.SMALLEST_FASTEST,
    },
}
_TAKEN: tuple[PreviewOutcome, ...] = ("holds", "shares", "ties_later")
"""Results worth reporting, best first."""


@dataclass(frozen=True)
class RecordImpact:
    """The records worth telling a submitter or reviewer about, out of every title a build competes for.

    A build competes in each combination of its restrictions, under every criterion. Most of
    those titles are ones it loses or ones that follow from another: the fastest 2x2 door is
    also the fastest 2x2 door of every narrower category. Both are left out, as are undecided
    titles, whose missing facts are named once in `missing`, and "first" titles, which age
    decides rather than the design.
    """

    records: tuple[PreviewRow, ...]
    missing: tuple[str, ...]
    """Facts the build lacks that keep some of its titles undecided, as metric names."""
    left: tuple[PreviewRow, ...] = ()

    @classmethod
    def of_submission(cls, rows: Sequence[PreviewRow]) -> Self:
        return cls(cls._headlines(cls._taken(rows)), cls._missing(rows))

    @classmethod
    def of_edit(cls, proposed: Sequence[PreviewRow], current: Sequence[PreviewRow]) -> Self:
        """Only what the edit changes, with each record's result before it."""
        before, after = dict(current), dict(proposed)
        taken = cls._taken(proposed)
        kept = {key for key, _ in taken}
        lost = [(key, record) for key, record in cls._taken(current) if key not in kept]
        # Headlines come first, so a title that follows from an unchanged one is not news.
        changed = [
            (key, edited)
            for key, record in cls._headlines(taken)
            if (edited := record.after_edit(before.get(key))) is not None
        ]
        beaten = [
            (key, edited)
            for key, record in cls._headlines([row for row in lost if row[0] in after])
            if (edited := after[key].after_edit(record)) is not None
        ]
        already_missing = cls._missing(current)
        return cls(
            (*changed, *beaten),
            tuple(name for name in cls._missing(proposed) if name not in already_missing),
            cls._headlines([row for row in lost if row[0] not in after]),
        )

    @staticmethod
    def _taken(rows: Sequence[PreviewRow]) -> list[PreviewRow]:
        return [row for row in rows if row[1].outcome in _TAKEN]

    @staticmethod
    def _missing(rows: Sequence[PreviewRow]) -> tuple[str, ...]:
        """Name the first fact each title waits for; later ones only matter if it ends in a tie."""
        facts: set[RecordFact] = set()
        for (category, criterion), record in rows:
            # The frontier asks for nothing the size and speed titles do not.
            if record.missing and criterion is not RecordCriterion.FRONTIER:
                facts.add(min(record.missing, key=criterion.comparison_fields(category.kind).index))
        return tuple(_FACT_METRICS[fact] for fact in RecordFact if fact in facts)

    @classmethod
    def _headlines(cls, rows: Sequence[PreviewRow]) -> tuple[PreviewRow, ...]:
        """Drop titles that follow from another with the same result; best results, then broadest, come first."""
        # A build with many restrictions competes in thousands of titles, too many to compare in pairs.
        # Whatever settles a title that was dropped also settles the titles below it, so comparing
        # with the kept ones is enough. Broad titles go first because they settle the most.
        kept: dict[PreviewOutcome, list[PreviewRow]] = {}
        for row in sorted(rows, key=lambda row: (len(row[0][0].restriction_ids), len(_SETTLED_BY.get(row[0][1], ())))):
            peers = kept.setdefault(row[1].outcome, [])
            if any(cls._settles(peer, row[0]) for peer, _ in peers):
                continue
            # Limits differ between categories of equally many restrictions, so a later one can be broader.
            peers[:] = [peer for peer in peers if not cls._settles(row[0], peer[0])]
            peers.append(row)
        headlines = [row for peers in kept.values() for row in peers]
        return tuple(
            sorted(
                headlines,
                key=lambda row: (
                    _TAKEN.index(row[1].outcome),
                    len(row[0][0].restriction_ids),
                    row[1].catalogue_name.inline,
                    row[1].edition,
                ),
            )
        )

    @staticmethod
    def _settles(title: RecordKey, other: RecordKey) -> bool:
        (category, criterion), (other_category, other_criterion) = title, other
        simpler = criterion in _SETTLED_BY.get(other_criterion, ())
        if category == other_category:
            return simpler
        return (simpler or criterion == other_criterion) and category.is_broader_than(other_category)


def preview_record(
    proposed: ComputedRecordResult,
    existing: ComputedRecordResult | None,
    build_id: int,
    record_id: int | None,
    *,
    release: RecordRelease | None,
) -> PreviewRecord:
    ranking = proposed.ranking
    mine = preview_metrics(proposed, build_id)
    # Publication omits candidates lacking the entry metric. An incomplete proposal can still supply it.
    kind = proposed.category.identity.kind
    # Utilities have no timings, and no records that compare them.
    primary_time = next((RecordFact(method) for method in timing_methods(kind)), RecordFact.OPENING)
    timing_key = _FACT_METRICS[primary_time]
    omitted: list[RecordFact] = []
    if proposed.criterion == RecordCriterion.FIRST and "completion_at" not in mine:
        omitted.append(RecordFact.COMPLETION_AT)
    if proposed.criterion in (RecordCriterion.SMALLEST, RecordCriterion.FASTEST_SMALLEST) and "volume" not in mine:
        omitted.append(RecordFact.FIXED_VOLUME)
    if proposed.criterion in (RecordCriterion.FASTEST, RecordCriterion.SMALLEST_FASTEST) and timing_key not in mine:
        omitted.append(primary_time)
    if proposed.criterion == RecordCriterion.FASTEST_SMALLEST and timing_key not in mine:
        volumes = [c.fixed_volume for c in proposed.category.candidates if c.fixed_volume is not None]
        if not volumes or mine.get("volume", (None,))[0] in (None, min(volumes)):
            omitted.append(primary_time)
    if proposed.frontier is not None and build_id not in proposed.frontier_entrants:
        if mine.get("volume") is None:
            omitted.append(RecordFact.FIXED_VOLUME)
        if timing_key not in mine:
            omitted.append(primary_time)
    missing = tuple(dict.fromkeys((*(gap.field for gap in ranking.gaps if gap.build_id == build_id), *omitted)))
    outcome: PreviewOutcome
    if missing:
        outcome = "undecided"
    elif build_id in ranking.holder_ids:
        shares = (
            any(build_id in p.holder_ids and len(p.holder_ids) > 1 for p in proposed.frontier.points)
            if proposed.frontier is not None
            else len(ranking.holder_ids) > 1
        )
        outcome = "shares" if shares else "holds"
    elif build_id in ranking.tied_ids:
        outcome = "ties_later"
    else:
        outcome = "loses"
    if proposed.frontier is not None:
        facts = tuple(RecordFact(method.value) for method in timing_methods(kind))
        numbers = {name: value for name, (value, _) in mine.items() if isinstance(value, int)}
        speed, _ = mine.get("speed", (None, None))
        timings = (
            (TICKS_PER_SECOND / speed,)
            if isinstance(speed, int | float)
            else tuple(numbers.get(_FACT_METRICS[fact]) for fact in facts)
        )
        frontier = FrontierImpact.compare(
            build_id,
            existing.frontier if existing else None,
            proposed.frontier,
            facts,
            FrontierPoint(numbers.get("volume"), timings, (), ()),
        )
        return PreviewRecord(
            record_id,
            proposed.category.identity.edition,
            proposed.title.catalogue_name,
            proposed.criterion,
            release,
            outcome,
            missing,
            tuple(PreviewHolder(holder, None, None, ()) for holder in frontier.rival_ids),
            frontier,
        )
    holders = []
    for holder in existing.ranking.holder_ids if existing else ():
        assert existing is not None
        metrics = preview_metrics(existing, holder)
        deltas = []
        for metric, (value, unit) in mine.items():
            if metric not in metrics:
                continue
            previous = metrics[metric][0]
            if isinstance(value, int | float) and isinstance(previous, int | float):
                diff = value - previous
            elif isinstance(value, str) and isinstance(previous, str):
                diff = (datetime.fromisoformat(value) - datetime.fromisoformat(previous)).total_seconds()
                unit = "seconds"
            else:
                continue
            deltas.append(MetricDelta(metric, unit, value, previous, diff))
        holders.append(PreviewHolder(holder, None, None, tuple(deltas)))
    return PreviewRecord(
        record_id,
        proposed.category.identity.edition,
        proposed.title.catalogue_name,
        proposed.criterion,
        release,
        outcome,
        missing,
        tuple(holders),
    )


def preview_metrics(result: ComputedRecordResult, build_id: int) -> dict[str, tuple[int | float | str, str]]:
    candidate = next(c for c in result.category.candidates if c.build_id == build_id)
    snapshot = metric_snapshot(result, candidate, include_competitor=True)
    # Completion breaks ties even for titles whose published measurement is size or speed.
    if candidate.completion_at is not None:
        snapshot["completion_at"] = candidate.completion_at.isoformat()
    return {
        name: (value, unit.value)
        for name, value, unit in snapshot_values(result.category.identity.kind.value, snapshot)
    }


@dataclass(frozen=True)
class PreviewInputs:
    revision: int | None
    snapshot: RecordSnapshot
    candidate: CandidateBuild
    releases: dict[int, RecordRelease]
    """The snapshot's releases by version ID."""
    catalogue_name: CatalogueName


class CandidateCache:
    """Confirmed candidates of each kind, kept until the kind's record input generation moves.

    Every change to a record input queues a recompute, which advances the generation.
    """

    def __init__(self) -> None:
        self._entries: dict[BuildKind, tuple[int, tuple[CandidateBuild, ...]]] = {}
        self._lock = asyncio.Lock()

    async def get(
        self, kind: BuildKind, generation: int, load: Callable[[], Awaitable[Sequence[CandidateBuild]]]
    ) -> tuple[CandidateBuild, ...]:
        """Return the candidates at `generation`, loading them with `load` on a miss.

        `load` must read the same database snapshot as `generation`.
        """
        async with self._lock:
            entry = self._entries.get(kind)
            if entry is not None and entry[0] == generation:
                return entry[1]
            sources = tuple(await load())
            if entry is None or entry[0] < generation:
                self._entries[kind] = (generation, sources)
            return sources


@dataclass(frozen=True)
class BuildProposal:
    """A staged edit or approval against a revision the caller has authorized."""

    build_id: int
    revision: int
    changes: dict[str, JSONValue]

    @classmethod
    def from_vote(cls, session: VoteSessionSnapshot, build_revision: int) -> Self | None:
        """What an open review asks voters to approve, or None once it closed or the build moved past it."""
        if not session.is_open:
            return None
        match session.target:
            case BuildEditVoteTarget(build_id=build_id, revision=revision, patch=patch) if patch:
                return cls(build_id, revision, dict(patch))
            case BuildVoteTarget(build_id=build_id, reviewed_revision=revision) if revision in {None, build_revision}:
                return cls(build_id, build_revision, {})
            case _:
                return None


type PreviewSubject = StoredDraft | SubmissionDetail | BuildProposal


class PreviewReader(Protocol):
    async def capture(
        self,
        subject: PreviewSubject,
        cache: CandidateCache,
    ) -> RecordPreview | PreviewInputs: ...

    async def capture_build(
        self, build_id: int, release_id: int | None, queries: BuildQueries, cache: CandidateCache
    ) -> RecordPreview | PreviewInputs: ...

    async def record_ids(self, keys: Collection[RecordKey]) -> dict[RecordKey, int]: ...


class PreviewUnitOfWork(UnitOfWork, Protocol):
    @property
    def build_queries(self) -> BuildQueries: ...

    @property
    def record_previews(self) -> PreviewReader: ...


class RecordPreviews:
    def __init__(
        self,
        engine: RecordComputationService,
        drafts: SubmissionDraftService,
        views: ViewerQueries,
        *,
        uow_factory: UnitOfWorkFactory[PreviewUnitOfWork],
        candidates: CandidateCache,
    ) -> None:
        self._uow_factory = uow_factory
        self.engine = engine
        self.drafts = drafts
        self.views = views
        self._candidates = candidates

    async def draft(self, identifier: UUID) -> RecordPreview:
        draft = await self.drafts.get_accessible(identifier)
        if draft.edit_source is None:
            return await self._submission(draft)
        source = draft.edit_source
        original = replace(draft.snapshot, answers=source.answers, category=source.category or draft.snapshot.category)
        return await self._edit(draft, replace(draft, snapshot=original))

    async def proposal(self, proposal: BuildProposal) -> RecordPreview:
        """Evaluate a private editor's staged changes against its saved revision."""
        if not proposal.changes:
            return await self._submission(proposal)
        return await self._edit(proposal, replace(proposal, changes={}))

    async def submission(self, identifier: UUID, review_session_id: int | None) -> RecordPreview:
        """Preview a submission's records. An edit is compared with the build before it."""
        submission = await self.views.submission(identifier, review_session_id=review_session_id)
        if submission.submission.kind != "edit":
            return await self._submission(submission)
        # Without its facts, an edit previews the reviewed revision as it stands.
        return await self._edit(submission, replace(submission, facts={}))

    async def build(self, build_id: int, release_id: int | None) -> RecordPreview:
        """Evaluate an approved build all-time or on a single Minecraft release."""
        async with self._uow_factory() as uow:
            inputs = await uow.record_previews.capture_build(build_id, release_id, uow.build_queries, self._candidates)
        if isinstance(inputs, RecordPreview):
            return inputs
        rows = await self.engine.results(inputs.snapshot, inputs.candidate, inputs.releases)
        return RecordPreview(
            inputs.revision, inputs.snapshot.captured_at, (), await self._describe(rows), inputs.catalogue_name
        )

    async def _submission(self, subject: PreviewSubject) -> RecordPreview:
        inputs = await self._capture(subject)
        if isinstance(inputs, RecordPreview):
            return inputs
        impact = RecordImpact.of_submission(await self._evaluate(inputs))
        return RecordPreview(
            inputs.revision,
            inputs.snapshot.captured_at,
            impact.missing,
            await self._describe(impact.records, dates=False),
            inputs.catalogue_name,
        )

    async def _edit(self, subject: PreviewSubject, original: PreviewSubject) -> RecordPreview:
        inputs, before = await self._capture(subject), await self._capture(original)
        # Either side can lack what it takes to enter a category, and then it has no rows.
        source = inputs if isinstance(inputs, PreviewInputs) else before
        if isinstance(source, RecordPreview):
            assert isinstance(inputs, RecordPreview)
            return replace(inputs, compared=True)
        impact = RecordImpact.of_edit(await self._evaluate(inputs, before), await self._evaluate(before, inputs))
        return RecordPreview(
            inputs.revision,
            source.snapshot.captured_at,
            inputs.missing_fields if isinstance(inputs, RecordPreview) else impact.missing,
            await self._describe(impact.records, dates=False),
            inputs.catalogue_name,
            compared=True,
            left=await self._describe(impact.left, dates=False),
        )

    async def _capture(self, subject: PreviewSubject) -> RecordPreview | PreviewInputs:
        """What ranks `subject`, or a preview without records when it cannot enter a category."""
        async with self._uow_factory() as uow:
            return await uow.record_previews.capture(subject, self._candidates)

    async def _evaluate(
        self, inputs: RecordPreview | PreviewInputs, other: RecordPreview | PreviewInputs | None = None
    ) -> tuple[PreviewRow, ...]:
        """The size and speed titles a build competes for. `other` is the build on the far side of an edit."""
        if isinstance(inputs, RecordPreview):
            return ()
        rows = await self.engine.preview(
            inputs.snapshot,
            inputs.candidate,
            inputs.releases,
            other=other.candidate if isinstance(other, PreviewInputs) else None,
        )
        return tuple((key, record) for key, record in rows if record.criterion is not RecordCriterion.FIRST)

    async def _describe(self, rows: Sequence[PreviewRow], *, dates: bool = True) -> tuple[PreviewRecord, ...]:
        """Fill in each title's ID and its holders' names, without `dates` leaving out completion dates."""
        if not rows:
            return ()
        holder_ids = sorted({holder.build_id for _, record in rows for holder in record.current_holders})
        async with self._uow_factory() as uow:
            titles = await uow.record_previews.record_ids({key for key, _ in rows})
            summaries = await uow.build_queries.get_public_summaries(holder_ids) if holder_ids else ()
        builds = {build.id: build for build in summaries}
        return tuple(
            replace(
                record,
                record_id=titles.get(key),
                frontier=record.frontier and record.frontier.with_deciding_timings(),
                current_holders=tuple(
                    self._name_holder(holder, builds.get(holder.build_id), dates=dates)
                    for holder in record.current_holders
                ),
            )
            for key, record in rows
        )

    @staticmethod
    def _name_holder(holder: PreviewHolder, build: PublicBuildSummary | None, *, dates: bool) -> PreviewHolder:
        if not dates:
            holder = replace(holder, deltas=tuple(delta for delta in holder.deltas if delta.metric != "completion_at"))
        if build is None:
            return holder
        return replace(
            holder,
            catalogue_name=build.catalogue_name,
            given_name=build.given_name,
            status=build.status,
            details_need_verification=build.details_need_verification,
        )
