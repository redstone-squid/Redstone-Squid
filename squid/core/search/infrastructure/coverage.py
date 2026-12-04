"""Coverage of current record standings in the search index."""

from sqlalchemy import Integer, Text, cast, literal, select, union_all

from squid.core.records.models import RecordVersionAlias
from squid.core.records.timeline_models import TimelineCurrent, TimelineTitle
from squid.core.search.models import SearchDocument, SearchProjectionQueueItem

# Each title is indexed at all-time and at each release an alias targets.
_current_keys = union_all(
    select((literal("record:") + cast(TimelineCurrent.title_id, Text)).label("key")).where(
        TimelineCurrent.releases.is_(None)
    ),
    select(
        (
            literal("record:") + cast(TimelineCurrent.title_id, Text) + "@" + cast(RecordVersionAlias.version_id, Text)
        ).label("key")
    )
    .join(TimelineTitle, TimelineTitle.id == TimelineCurrent.title_id)
    .join(
        RecordVersionAlias,
        (RecordVersionAlias.edition == TimelineTitle.edition)
        & TimelineCurrent.releases.contains(cast(RecordVersionAlias.version_id, Integer)),
    ),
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
