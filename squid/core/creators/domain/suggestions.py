"""What people ask to change about a creator, and how staff answer."""

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import ClassVar, Final, Literal
from uuid import UUID

from whenever import Instant

from squid.core.creators.domain.handles import Handle
from squid.core.creators.domain.profiles import MAX_DISPLAY_NAME_LENGTH, normalize_profile_text
from squid.core.errors import ValidationError
from squid.core.i18n import tr
from squid.core.validation import FieldErrorCode, SimpleIssue

MAX_SUGGESTED_HANDLES: Final = 10
MAX_SOURCE_LENGTH: Final = 1000
OWNER_ANSWER_DAYS: Final = 14
"""How long the owner of a claimed page has to answer before staff may merge another page into it."""


class SuggestionStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


@dataclass(frozen=True, slots=True)
class CreatorChange:
    """What one suggestion asks for. Everything present is asked for together."""

    display_name: str | None = None
    handles: tuple[Handle, ...] = ()
    removed_handle_ids: tuple[int, ...] = ()
    credit_ids: tuple[UUID, ...] = ()
    merge: UUID | None = None
    """Another creator's public ID, which would lead to this one."""
    source: str = ""

    def validated(self) -> CreatorChange:
        """This change with its text normalized, once it asks for something and says why."""
        name = normalize_profile_text(
            self.display_name,
            field_id="display_name",
            field_name=tr(t"creators-field-name = Name"),
            limit=MAX_DISPLAY_NAME_LENGTH,
        )
        source = (
            normalize_profile_text(
                self.source,
                field_id="source",
                field_name=tr(t"creators-field-source = How you know"),
                limit=MAX_SOURCE_LENGTH,
                allow_newlines=True,
            )
            or ""
        )
        handles = tuple({(handle.platform, handle.key): handle for handle in self.handles}.values())
        if len(handles) > MAX_SUGGESTED_HANDLES:
            raise ValidationError(tr(t"creators-too-many-handles = Suggest at most 10 accounts or links at once."))
        if not (name or handles or self.removed_handle_ids or self.credit_ids or self.merge):
            raise ValidationError(tr(t"creators-empty-suggestion = Say what should change."))
        if (handles or self.removed_handle_ids or self.merge) and not source:
            raise ValidationError(
                tr(t"creators-source-required = Say how you know."),
                issues=(SimpleIssue(field="source", code=FieldErrorCode.REQUIRED),),
            )
        return CreatorChange(name, handles, self.removed_handle_ids, self.credit_ids, self.merge, source)


@dataclass(frozen=True, slots=True)
class SuggestionDecision:
    """Staff's answer to one suggestion. Whatever it leaves out is rejected."""

    handles: Mapping[int, Literal["public", "staff"]] = field(default_factory=dict)
    """The suggested handles to keep, by position, and who may see each."""
    credit_ids: Collection[UUID] = ()
    reassign: bool = False
    """Whether to take credits that already belong to someone else."""


@dataclass(frozen=True, slots=True)
class SuggestionResolved:
    """Staff settled a suggestion, so its author should hear."""

    event_type: ClassVar[str] = "creator_suggestion.resolved"
    aggregate_kind: ClassVar[str] = "creator_suggestion"
    schema_version: ClassVar[int] = 1

    aggregate_id: int

    def payload(self) -> dict[str, object]:
        return {}


def owner_answer_due(filed_at: Instant) -> Instant:
    return filed_at.add(hours=24 * OWNER_ANSWER_DAYS)
