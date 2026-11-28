"""Domain events published by submission drafts."""

from dataclasses import dataclass
from typing import ClassVar
from uuid import UUID


@dataclass(frozen=True, slots=True)
class DraftEditorAdded:
    """An owner invited an account to edit a draft.

    Event aggregates have integer IDs, so the event belongs to the invited account and
    carries the draft in its payload.
    """

    event_type: ClassVar[str] = "submission_draft.editor_added"
    aggregate_kind: ClassVar[str] = "account"
    schema_version: ClassVar[int] = 1

    aggregate_id: int
    draft_id: UUID

    def payload(self) -> dict[str, object]:
        return {"draft_id": str(self.draft_id)}
