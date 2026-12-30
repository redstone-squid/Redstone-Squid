"""Coverage of current record results in the search index."""

from sqlalchemy import Integer, Select, Text, cast, func, literal, or_, select, union_all
from sqlalchemy.orm import aliased
from sqlalchemy.sql.elements import ColumnElement

from squid.core.records.infrastructure.reads import RecordCategory, RecordVersionAlias, TimelineCurrent
from squid.core.records.timeline_models import TimelineOutcomeBuild
from squid.core.search.models import SearchDocument, SearchProjectionQueueItem

_targets = (
    select(RecordVersionAlias.edition, RecordVersionAlias.version_id)
    .where(RecordVersionAlias.version_id.is_not(None))
    .distinct()
    .subquery()
)
_all_time = aliased(TimelineCurrent)


def _holders(result: type[TimelineCurrent]) -> ColumnElement[list[int]]:
    holder = TimelineOutcomeBuild
    return func.array(
        select(holder.build_id)
        .where(holder.outcome_id == result.outcome_id, ~holder.tied)
        .order_by(holder.build_id)
        .correlate(result)
        .scalar_subquery()
    )


# Outcomes also differ in facts a search result does not show, such as who came second.
_held_alike = (
    (_all_time.record_id == TimelineCurrent.record_id)
    & _all_time.releases.is_(None)
    & or_(_all_time.outcome_id == TimelineCurrent.outcome_id, _holders(_all_time) == _holders(TimelineCurrent))
)


def shared_releases(record_id: int) -> Select[int]:
    """Select the alias target versions at which the all-time holders of a record hold it too."""
    return (
        select(_targets.c.version_id)
        .join(TimelineCurrent, TimelineCurrent.releases.contains(cast(_targets.c.version_id, Integer)))
        .join(_all_time, _held_alike)
        .where(TimelineCurrent.record_id == record_id)
        .order_by(_targets.c.version_id)
    )


# Each record is indexed at all-time, and at each release an alias targets where its holders differ.
_current_keys = union_all(
    select((literal("record:") + cast(TimelineCurrent.record_id, Text)).label("key")).where(
        TimelineCurrent.releases.is_(None)
    ),
    select(
        (literal("record:") + cast(TimelineCurrent.record_id, Text) + "@" + cast(_targets.c.version_id, Text)).label(
            "key"
        )
    )
    .join(RecordCategory, RecordCategory.id == TimelineCurrent.category_id)
    .join(
        _targets,
        (_targets.c.edition == RecordCategory.edition)
        & TimelineCurrent.releases.contains(cast(_targets.c.version_id, Integer)),
    )
    .where(~select(_all_time.id).where(_held_alike).correlate(TimelineCurrent).exists()),
).subquery()
missing_current_records = select(_current_keys.c.key).where(
    ~select(SearchDocument.id)
    .where(
        SearchDocument.resource_kind == "record",
        SearchDocument.source_key == _current_keys.c.key,
        SearchDocument.status == "current",
    )
    .exists()
)
pending_record_requests = select(SearchProjectionQueueItem.enqueued_at).where(
    SearchProjectionQueueItem.resource_kind == "record",
    SearchProjectionQueueItem.dead_at.is_(None),
)
