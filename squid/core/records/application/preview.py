"""Compare one proposed candidate with the approved population at a point in time."""

import asyncio
from collections.abc import Awaitable, Callable, Collection, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from functools import partial
from typing import TYPE_CHECKING, Literal, Protocol
from uuid import UUID

from squid.core.builds.application.queries import BuildQueries
from squid.core.builds.domain.models import PublicBuildStatus
from squid.core.catalogue.domain.titles import CatalogueName
from squid.core.errors import JSONValue
from squid.core.records.application.candidates import CandidateBuild
from squid.core.records.application.computation.results import ComputedRecordResult
from squid.core.records.application.computation.snapshots import RecordSnapshot
from squid.core.records.application.measurements import metric_snapshot
from squid.core.records.application.metrics import snapshot_values
from squid.core.records.domain import BuildKind, CandidateGap, RecordCriterion, RecordFact
from squid.core.records.domain.categories import CategoryIdentity
from squid.core.records.domain.frontier import FrontierPoint
from squid.core.records.domain.models import RecordRelease
from squid.core.unit_of_work import UnitOfWork, UnitOfWorkFactory
from squid.core.versions.domain import Edition

if TYPE_CHECKING:
    from squid.core.auth.application.viewer import ViewerQueries
    from squid.core.records.application.computation import RecordComputationService
    from squid.core.submissions.application.drafts import StoredDraft, SubmissionDraftService
    from squid.core.submissions.application.reviews import SubmissionDetail
    from squid.core.versions.application.services import VersionService


@dataclass(frozen=True)
class PreviewGap:
    fact: RecordFact
    fields: tuple[str, ...]
    build_id: int | None


@dataclass(frozen=True)
class MetricDelta:
    metric: str
    unit: str
    candidate: int | str
    holder: int | str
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
    """A record the build would enter, at all-time (`release` None) or at one release.

    `record_id` is the title's, or None when the title has never been published. In a
    preview of an edit, `previous_outcome` is the build's standing before the edit, or None
    when the build is not in this record yet.
    """

    record_id: int | None
    edition: Edition
    catalogue_name: CatalogueName
    criterion: RecordCriterion
    release: RecordRelease | None
    outcome: PreviewOutcome
    missing: tuple[PreviewGap, ...]
    current_holders: tuple[PreviewHolder, ...]
    frontier_gained: tuple[FrontierPoint, ...] = ()
    frontier_matched: tuple[FrontierPoint, ...] = ()
    frontier_displaced: tuple[FrontierPoint, ...] = ()
    previous_outcome: PreviewOutcome | None = None

    @property
    def identity(self) -> tuple[Edition, str, RecordCriterion, int | None]:
        """What makes this the same record in two previews of one build."""
        release = self.release.version_id if self.release is not None else None
        return self.edition, self.catalogue_name.inline, self.criterion, release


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
    """When compared, the records the build is in now and would leave, at their current standing."""

    def compared_with(self, current: RecordPreview) -> RecordPreview:
        """This preview of an edit, with each record's standing in `current`, the build before it."""
        before = {record.identity: record for record in current.records}
        after = {record.identity for record in self.records}
        return replace(
            self,
            compared=True,
            records=tuple(
                replace(
                    record, previous_outcome=previous.outcome if (previous := before.get(record.identity)) else None
                )
                for record in self.records
            ),
            left=tuple(record for identity, record in before.items() if identity not in after),
        )


_FACT_FIELDS = {
    RecordFact.COMPLETION_AT: ("completion",),
    RecordFact.FIXED_VOLUME: ("capture_width", "capture_height", "capture_depth"),
    RecordFact.OPENING: ("opening_time",),
    RecordFact.OPENING_VISIBLE: ("visible_opening_time",),
    RecordFact.CLOSING: ("closing_time",),
    RecordFact.CLOSING_VISIBLE: ("visible_closing_time",),
    RecordFact.OPENING_RESET: ("opening_reset_time",),
    RecordFact.CLOSING_RESET: ("closing_reset_time",),
    RecordFact.EXTENSION: ("extension_time",),
    RecordFact.RETRACTION: ("retraction_time",),
    RecordFact.EXTENSION_RESET: ("extension_reset_time",),
    RecordFact.RETRACTION_RESET: ("retraction_reset_time",),
}


type TitleKey = tuple[CategoryIdentity, RecordCriterion]


def preview_record(
    proposed: ComputedRecordResult,
    existing: ComputedRecordResult | None,
    build_id: int,
    record_id: int | None,
    *,
    release: RecordRelease | None,
) -> PreviewRecord:
    resolution = proposed.resolution
    relevant = tuple(
        gap
        for gap in resolution.gaps
        if gap.build_id == build_id or build_id in resolution.holder_ids or build_id in resolution.tied_ids
    )
    mine = preview_metrics(proposed, build_id)
    # Publication omits candidates lacking the entry metric. An incomplete proposal can still supply it.
    kind = proposed.category.identity.kind
    primary_time = RecordFact.OPENING if kind in (BuildKind.DOOR, BuildKind.ENTRANCE) else RecordFact.RETRACTION
    timing_key = "opening_time" if kind in (BuildKind.DOOR, BuildKind.ENTRANCE) else "retraction_time"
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
    if proposed.frontier is not None and build_id not in {e.build_id for e in proposed.frontier_candidates}:
        if mine.get("volume") is None:
            omitted.append(RecordFact.FIXED_VOLUME)
        if timing_key not in mine:
            omitted.append(primary_time)
    relevant = tuple(dict.fromkeys((*relevant, *(CandidateGap(build_id, field) for field in omitted))))
    outcome: PreviewOutcome
    before = existing.frontier.points if existing and existing.frontier else ()
    after = proposed.frontier.points if proposed.frontier else ()
    old = {(p.volume, p.timings) for p in before}
    current = {(p.volume, p.timings) for p in after}
    gained = tuple(p for p in after if build_id in p.holder_ids and (p.volume, p.timings) not in old)
    matched = tuple(p for p in after if build_id in (*p.holder_ids, *p.tied_ids) and (p.volume, p.timings) in old)
    displaced = tuple(p for p in before if (p.volume, p.timings) not in current)
    if relevant:
        outcome = "undecided"
    elif build_id in resolution.holder_ids:
        shares = (
            any(build_id in p.holder_ids and len(p.holder_ids) > 1 for p in after)
            if after
            else len(resolution.holder_ids) > 1
        )
        outcome = "shares" if shares else "holds"
    elif build_id in resolution.tied_ids:
        outcome = "ties_later"
    else:
        outcome = "loses"
    holders = []
    for holder in existing.resolution.holder_ids if existing else ():
        assert existing is not None
        metrics = preview_metrics(existing, holder)
        deltas = []
        for metric, (value, unit) in mine.items():
            if metric not in metrics:
                continue
            previous = metrics[metric][0]
            if isinstance(value, int) and isinstance(previous, int):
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
        tuple(
            PreviewGap(gap.field, _FACT_FIELDS[gap.field], gap.build_id if gap.build_id > 0 else None)
            for gap in relevant
        ),
        tuple(holders),
        gained,
        matched,
        displaced,
    )


def preview_metrics(result: ComputedRecordResult, build_id: int) -> dict[str, tuple[int | str, str]]:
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


class PreviewReader(Protocol):
    async def capture(
        self,
        subject: StoredDraft | SubmissionDetail | BuildProposal,
        resolve_versions: Callable[[str], Awaitable[list[str]]],
        cache: CandidateCache,
    ) -> RecordPreview | PreviewInputs: ...

    async def capture_build(
        self, build_id: int, release_id: int | None, queries: BuildQueries, cache: CandidateCache
    ) -> RecordPreview | PreviewInputs: ...

    async def title_ids(self, keys: Collection[TitleKey]) -> dict[TitleKey, int]: ...


class PreviewUnitOfWork(UnitOfWork, Protocol):
    @property
    def build_queries(self) -> BuildQueries: ...

    @property
    def record_previews(self) -> PreviewReader: ...


class RecordPreviews:
    def __init__(
        self,
        engine: RecordComputationService,
        versions: VersionService,
        drafts: SubmissionDraftService,
        views: ViewerQueries,
        *,
        uow_factory: UnitOfWorkFactory[PreviewUnitOfWork],
        candidates: CandidateCache,
    ) -> None:
        self._uow_factory = uow_factory
        self.versions = versions
        self.engine = engine
        self.drafts = drafts
        self.views = views
        self._candidates = candidates

    async def draft(self, identifier: UUID) -> RecordPreview:
        draft = await self.drafts.get_accessible(identifier)
        proposed = await self._evaluate(draft)
        if draft.edit_source is None:
            return proposed
        original = replace(draft.snapshot, answers=draft.edit_source.answers)
        return proposed.compared_with(await self._evaluate(replace(draft, snapshot=original)))

    async def proposal(self, proposal: BuildProposal) -> RecordPreview:
        """Evaluate a private editor's staged changes against its saved revision."""
        proposed = await self._evaluate(proposal)
        if not proposal.changes:
            return proposed
        return proposed.compared_with(await self._evaluate(replace(proposal, changes={})))

    async def submission(self, identifier: UUID, review_session_id: int | None) -> RecordPreview:
        """Preview a submission's records. An edit is also compared with the build before it."""
        submission = await self.views.submission(identifier, review_session_id=review_session_id)
        proposed = await self._evaluate(submission)
        if submission.submission.kind != "edit":
            return proposed
        # Without its facts, an edit previews the reviewed revision as it stands.
        return proposed.compared_with(await self._evaluate(replace(submission, facts={})))

    async def build(self, build_id: int, release_id: int | None) -> RecordPreview:
        """Evaluate an approved build all-time or on a single Minecraft release."""
        async with self._uow_factory() as uow:
            inputs = await uow.record_previews.capture_build(build_id, release_id, uow.build_queries, self._candidates)
        if isinstance(inputs, RecordPreview):
            return inputs
        rows = await self.engine.standings(inputs.snapshot, inputs.candidate, inputs.releases)
        return await self._describe(inputs, rows)

    async def _evaluate(self, subject: StoredDraft | SubmissionDetail | BuildProposal) -> RecordPreview:
        async with self._uow_factory() as uow:
            inputs = await uow.record_previews.capture(subject, partial(self.versions.resolve_spec), self._candidates)
        if isinstance(inputs, RecordPreview):
            return inputs
        rows = await self.engine.preview(inputs.snapshot, inputs.candidate, inputs.releases)
        return await self._describe(inputs, rows)

    async def _describe(self, inputs: PreviewInputs, rows: Sequence[tuple[TitleKey, PreviewRecord]]) -> RecordPreview:
        holder_ids = sorted({holder.build_id for _, record in rows for holder in record.current_holders})
        async with self._uow_factory() as uow:
            titles = await uow.record_previews.title_ids({key for key, _ in rows})
            summaries = await uow.build_queries.get_public_summaries(holder_ids) if holder_ids else ()
        builds = {build.id: build for build in summaries}
        results = tuple(
            replace(
                record,
                record_id=titles.get(key),
                current_holders=tuple(
                    replace(
                        holder,
                        catalogue_name=build.catalogue_name,
                        given_name=build.given_name,
                        status=build.status,
                        details_need_verification=build.details_need_verification,
                    )
                    if (build := builds.get(holder.build_id))
                    else holder
                    for holder in record.current_holders
                ),
            )
            for key, record in rows
        )
        return RecordPreview(inputs.revision, inputs.snapshot.captured_at, (), results, inputs.catalogue_name)
