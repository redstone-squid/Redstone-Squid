"""Coverage of current records in the search index."""

from sqlalchemy import Text, cast, literal, select

from squid.core.records.models import RecordResult
from squid.core.search.models import SearchDocument, SearchProjectionQueueItem

missing_current_records = select(RecordResult.id).where(
    ~select(SearchDocument.id)
    .where(
        SearchDocument.resource_kind == "record",
        SearchDocument.source_key == literal("record:") + cast(RecordResult.record_id, Text),
        SearchDocument.status == "current",
        SearchDocument.document_data["result_id"].astext == cast(RecordResult.id, Text),
    )
    .exists()
)
pending_record_requests = select(SearchProjectionQueueItem.enqueued_at).where(
    SearchProjectionQueueItem.resource_kind == "record",
    SearchProjectionQueueItem.dead_at.is_(None),
)
