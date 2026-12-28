"""A creator's public work, including improvements within comparable builds."""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Self

from squid.core.builds.application.queries import CreatorBuilds, PublicBuildSummary
from squid.core.builds.domain import BuildCategory
from squid.core.builds.domain.timing import TimingConvention
from squid.core.records.domain import RecordFact
from squid.core.records.domain.build_records import BuildRecords, BuildTitle
from squid.core.tags.domain import TagSemanticKind
from squid.core.tags.official import OFFICIAL_TAGS
from squid.core.versions.domain import Edition


@dataclass(frozen=True, slots=True)
class Milestone:
    build_id: int
    submitted: datetime | None
    value: int


@dataclass(frozen=True, slots=True)
class PersonalBest:
    category: str
    edition: Edition | None
    measurement: RecordFact
    improvements: tuple[Milestone, ...]


@dataclass(frozen=True, slots=True)
class Portfolio:
    builds: CreatorBuilds
    bests: tuple[PersonalBest, ...]
    current: tuple[BuildTitle, ...]
    former: tuple[BuildTitle, ...]

    @classmethod
    def of(
        cls, builds: CreatorBuilds, summaries: Sequence[PublicBuildSummary], titles: Mapping[int, BuildRecords]
    ) -> Self:
        """Track strict improvements by submission date. Undated builds can set a best without a date."""
        series: dict[tuple[str, Edition | None, RecordFact], list[Milestone]] = defaultdict(list)
        for build in sorted(summaries, key=lambda b: (b.created_at is None, b.created_at, b.id)):
            if build.details_need_verification or build.category not in (
                BuildCategory.DOOR,
                BuildCategory.ENTRANCE,
                BuildCategory.EXTENDER,
                BuildCategory.UTILITY,
            ):
                continue
            if build.scaling is not None:
                # Its measurements are one example's, so they aren't a best at anything.
                continue
            if build.category is BuildCategory.UTILITY and not any(
                (definition := OFFICIAL_TAGS.get(tag.key))
                and definition.kind == TagSemanticKind.PATTERN
                and build.category.value in definition.applies_to
                for tag in build.tags
            ):
                continue
            editions: set[Edition | None] = {span.first.edition for span in build.version_ranges} or {None}
            for fact, value, uncertain in (
                (RecordFact.FIXED_VOLUME, build.volume, build.volume_approximate or build.volume_conflict),
                (RecordFact.OPENING, build.opening_time, build.opening_time_approximate),
                (RecordFact.CLOSING, build.closing_time, build.closing_time_approximate),
            ):
                if uncertain or value is None:
                    continue
                if fact != RecordFact.FIXED_VOLUME:
                    value = TimingConvention.convert_ticks(value, build.timing_convention)
                    if value is None or value < 0:
                        continue
                for edition in editions:
                    points = series[build.catalogue_name.inline, edition, fact]
                    if not points or value < points[-1].value:
                        point = Milestone(build.id, build.created_at, value)
                        if points and points[-1].submitted is None:
                            points[-1] = point
                        else:
                            points.append(point)

        # One creator can replace their own holder, or hold the same title across releases.
        current: dict[int, BuildTitle] = {}
        former: dict[int, BuildTitle] = {}
        for records in titles.values():
            for title in records.held:
                if title.all_time or title.record_id not in current:
                    current[title.record_id] = title
            for title in records.former:
                previous = former.get(title.record_id)
                if previous is None or previous.until is None or (title.until and title.until > previous.until):
                    former[title.record_id] = title

        bests = [PersonalBest(name, edition, fact, tuple(points)) for (name, edition, fact), points in series.items()]
        bests.sort(key=lambda b: (-len(b.improvements), b.category, b.edition or "", b.measurement))
        return cls(
            builds,
            tuple(bests),
            tuple(sorted(current.values(), key=lambda t: (t.catalogue_name.inline, t.edition, t.record_id))),
            tuple(
                sorted(
                    (t for k, t in former.items() if k not in current),
                    key=lambda t: (t.until is not None, t.until, t.record_id),
                    reverse=True,
                )
            ),
        )
