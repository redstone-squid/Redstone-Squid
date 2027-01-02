"""Authenticated notification preference, subscription, and inbox schemas."""

from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from squid.api.pagination import PageAnchor
from squid.core.builds.domain.models import PublicBuildStatus
from squid.core.builds.domain.opening_filter import MAX_EXPRESSION_LENGTH, DoorOpeningFilter
from squid.core.catalogue.domain.titles import CatalogueName
from squid.core.conversations.domain import EventKind
from squid.core.errors import ValidationError
from squid.core.filters import MatchMode
from squid.core.notifications import NotificationPreferences, RecordSubscriptionFilter, SubscriptionKind, TagPredicate
from squid.core.notifications.application import FollowedSubject, Inbox, InboxEntry
from squid.core.notifications.domain import (
    NotificationKind,
    NotifiedBuild,
    NotifiedEntry,
    NotifiedRecord,
    ReleaseTransition,
    SubscriptionTarget,
)
from squid.core.records.domain.events import FrontierGain
from squid.core.records.domain.models import DOOR_SIZE_PATTERN, RecordCriterion


class NotificationPreferencesDetail(BaseModel):
    """The account's notification channel preferences."""

    model_config = ConfigDict(extra="forbid")

    revision: int
    web_enabled: bool
    dm_enabled: bool
    dm_suspended: bool

    @classmethod
    def from_domain(cls, preferences: NotificationPreferences) -> NotificationPreferencesDetail:
        return cls(
            revision=preferences.revision,
            web_enabled=preferences.web_enabled,
            dm_enabled=preferences.dm_enabled,
            dm_suspended=preferences.dm_suspended_at is not None,
        )


class NotificationPreferenceUpdate(BaseModel):
    """Replacement settings for the web inbox and Discord direct messages.

    An omitted channel defaults to disabled; this model is not a partial update.
    """

    model_config = ConfigDict(extra="forbid")

    web_enabled: bool = False
    dm_enabled: bool = False


class TagPredicateInput(BaseModel):
    """A required tag presence or exact typed value."""

    model_config = ConfigDict(extra="forbid")

    tag_id: int = Field(ge=1)
    operator: Literal["present", "exact"] = "present"
    value: Annotated[str, Field(max_length=128)] | int | float | bool | None = None

    @model_validator(mode="after")
    def validate_value(self) -> Self:
        TagPredicate(tag_id=self.tag_id, operator=self.operator, value=self.value)
        return self

    def to_domain(self) -> TagPredicate:
        return TagPredicate(tag_id=self.tag_id, operator=self.operator, value=self.value)


class RecordFilterInput(BaseModel):
    """Broad structured predicates for record-gain subscriptions."""

    model_config = ConfigDict(extra="forbid")

    build_kinds: set[Literal["door", "entrance", "extender", "flying_machine", "utility"]] = Field(default_factory=set)
    criteria: set[RecordCriterion] = Field(default_factory=set)
    version_scopes: set[str] = Field(default_factory=set)
    door_sizes: set[Annotated[str, Field(pattern=DOOR_SIZE_PATTERN, examples=["3x3", "3x3x2"])]] = Field(
        default_factory=set, max_length=16, description="Door openings, as `GET /v1/records/choices` names them."
    )
    opening: str = Field(default="", max_length=MAX_EXPRESSION_LENGTH, examples=["square", "3+x3+"])
    tag_match: MatchMode = MatchMode.ALL
    tags: list[TagPredicateInput] = Field(default_factory=list, max_length=8)

    def to_domain(self) -> RecordSubscriptionFilter:
        return RecordSubscriptionFilter(
            build_kinds=frozenset(self.build_kinds),
            criteria=frozenset(self.criteria),
            version_scopes=frozenset(self.version_scopes),
            door_sizes=frozenset(self.door_sizes),
            opening=DoorOpeningFilter.parse(self.opening),
            tag_match=self.tag_match,
            tags=tuple(tag.to_domain() for tag in self.tags),
        )


class NotificationSubscriptionCreate(BaseModel):
    """A subscription to a creator, a record, or a record filter.

    Each kind requires its own subject and forbids the others: creator_id for a
    creator, record_id for a record, and filter for a record filter. A record follow
    watches record_scope: all_time when omitted, an alias such as up_to_date, or a
    release ID.
    """

    model_config = ConfigDict(extra="forbid")

    kind: SubscriptionKind
    creator_id: UUID | None = None
    record_id: int | None = None
    record_scope: str | None = None
    filter: RecordFilterInput | None = None
    search_query: str | None = None

    @model_validator(mode="after")
    def validate_shape(self) -> Self:
        try:
            self.to_target()
        except ValidationError as error:
            raise ValueError(str(error)) from error
        return self

    def to_target(self) -> SubscriptionTarget:
        scope = self.record_scope or ("all_time" if self.record_id is not None else None)
        return SubscriptionTarget(
            self.kind,
            self.creator_id,
            self.record_id,
            None if self.filter is None else self.filter.to_domain(),
            scope,
            self.search_query,
        )


class NotificationSubscriptionDetail(BaseModel):
    """One caller-owned subscription and how to show it.

    subject_label and subject_href are null for filters, and for a subject that no
    longer exists. filter_summary is a localized description of a filter's predicates.
    """

    model_config = ConfigDict(extra="forbid")

    id: int
    kind: SubscriptionKind
    creator_id: UUID | None
    record_id: int | None
    record_scope: str | None
    search_query: str | None = None
    filter: dict[str, object] | None
    subject_label: str | None
    subject_href: str | None
    filter_summary: str | None

    @classmethod
    def from_domain(cls, follow: FollowedSubject) -> NotificationSubscriptionDetail:
        subscription = follow.subscription
        criteria_filter = None if subscription.record_filter is None else subscription.record_filter.as_dict()
        if criteria_filter is not None:
            criteria_filter["criteria"] = criteria_filter.pop("base_titles")
            criteria_filter.setdefault("door_sizes", [])
        return cls(
            id=subscription.id,
            kind=subscription.kind,
            creator_id=subscription.creator_id,
            record_id=subscription.record_id,
            record_scope=subscription.record_scope,
            filter=dict(criteria_filter) if criteria_filter is not None else None,
            search_query=subscription.search_query,
            subject_label=follow.label,
            subject_href=follow.href,
            filter_summary=None if follow.filter_summary is None else follow.filter_summary.resolve(),
        )


class NotifiedBuildDetail(BaseModel):
    """A build named by a notification, with its current names when available."""

    model_config = ConfigDict(extra="forbid")

    id: int
    catalogue_name: CatalogueName | None
    status: PublicBuildStatus
    given_name: str | None

    @classmethod
    def from_domain(cls, build: NotifiedBuild) -> NotifiedBuildDetail:
        return cls(
            id=build.id,
            catalogue_name=build.catalogue_name,
            given_name=build.given_name,
            status=build.status,
        )


class NotifiedRecordDetail(BaseModel):
    """The record name at delivery time. Older snapshots carry only historical_label."""

    model_config = ConfigDict(extra="forbid")

    id: int
    catalogue_name: CatalogueName | None
    historical_label: str | None
    frontier_gains: tuple[FrontierGain, ...] = ()
    version_id: int | None = Field(default=None, description="The release the change was at; null for all-time.")

    @classmethod
    def from_domain(cls, record: NotifiedRecord) -> NotifiedRecordDetail:
        return cls(
            id=record.id,
            catalogue_name=record.catalogue_name,
            historical_label=record.historical_label,
            frontier_gains=record.frontier_gains,
            version_id=record.version_id,
        )


class NotifiedEntryDetail(BaseModel):
    """A case message or decision. author is null when staff signed as Staff; reasons are codes."""

    model_config = ConfigDict(extra="forbid")

    event: EventKind | None
    author: str | None
    body: str | None
    reasons: list[str]

    @classmethod
    def from_domain(cls, entry: NotifiedEntry) -> NotifiedEntryDetail:
        return cls(event=entry.event, author=entry.author, body=entry.body, reasons=list(entry.reasons))


class BuildOutcomeNotification(BaseModel):
    """The caller's submission was approved or rejected. entry is the staff decision, if staff made it."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal[NotificationKind.BUILD_CONFIRMED, NotificationKind.BUILD_DENIED]
    build: NotifiedBuildDetail
    entry: NotifiedEntryDetail | None


class CaseNotification(BaseModel):
    """Staff wrote to the caller about a submission, or the submitter wrote to staff."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal[NotificationKind.CASE_UPDATE, NotificationKind.STAFF_CASE_REPLY]
    build: NotifiedBuildDetail
    entry: NotifiedEntryDetail


class SearchMatchNotification(BaseModel):
    kind: Literal[NotificationKind.SEARCH_MATCH]
    build: NotifiedBuildDetail


class CreatorBuildNotification(BaseModel):
    """A build by followed creators was approved for the first time."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal[NotificationKind.CREATOR_BUILD_CONFIRMED]
    build: NotifiedBuildDetail
    account_ids: list[UUID]


class SuggestionResolvedNotification(BaseModel):
    kind: Literal[NotificationKind.SUGGESTION_RESOLVED]
    name: str
    approved: int
    total: int


class DraftSharedNotification(BaseModel):
    """The caller was invited to edit a submission draft. draft_title is its build name, if set."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal[NotificationKind.DRAFT_SHARED]
    draft_id: UUID
    draft_title: str | None


class StaffSubmissionNotification(BaseModel):
    """A submitted build is awaiting staff review."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal[NotificationKind.STAFF_BUILD_SUBMITTED]
    build: NotifiedBuildDetail


class RecordGainedNotification(BaseModel):
    """A build newly holds one or more records."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal[NotificationKind.RECORD_GAINED]
    build: NotifiedBuildDetail
    records: list[NotifiedRecordDetail] = Field(min_length=1)


class RecordAliasNotification(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal[NotificationKind.RECORD_ALIAS_CHANGED]
    transition: ReleaseTransition
    records: list[NotifiedRecordDetail] = Field(min_length=1)


class RecordRetiredNotification(BaseModel):
    """Followed records no longer have any eligible builds."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal[NotificationKind.RECORD_RETIRED]
    records: list[NotifiedRecordDetail] = Field(min_length=1)


type NotificationPayload = Annotated[
    BuildOutcomeNotification
    | SearchMatchNotification
    | CreatorBuildNotification
    | SuggestionResolvedNotification
    | DraftSharedNotification
    | StaffSubmissionNotification
    | RecordGainedNotification
    | RecordAliasNotification
    | RecordRetiredNotification
    | CaseNotification,
    Field(discriminator="kind"),
]


class InboxNotificationDetail(BaseModel):
    """One inbox item. href is the site path it links to, if any."""

    model_config = ConfigDict(extra="forbid")

    id: int
    revision: int
    created_at: datetime
    read_at: datetime | None
    href: str | None
    payload: NotificationPayload

    @classmethod
    def from_domain(cls, entry: InboxEntry) -> InboxNotificationDetail:
        message = entry.message
        build = None if message.build is None else NotifiedBuildDetail.from_domain(message.build)
        records = [NotifiedRecordDetail.from_domain(record) for record in message.records]
        case_entry = None if message.entry is None else NotifiedEntryDetail.from_domain(message.entry)
        payload: NotificationPayload
        match message.kind:
            case NotificationKind.BUILD_CONFIRMED | NotificationKind.BUILD_DENIED:
                assert build is not None
                payload = BuildOutcomeNotification(kind=message.kind, build=build, entry=case_entry)
            case NotificationKind.SEARCH_MATCH:
                assert build is not None
                payload = SearchMatchNotification(kind=message.kind, build=build)
            case NotificationKind.CREATOR_BUILD_CONFIRMED:
                assert build is not None
                payload = CreatorBuildNotification(
                    kind=message.kind, build=build, account_ids=list(message.account_ids)
                )
            case NotificationKind.SUGGESTION_RESOLVED:
                assert message.suggestion is not None
                payload = SuggestionResolvedNotification(
                    kind=message.kind,
                    name=message.suggestion.name,
                    approved=message.suggestion.approved,
                    total=message.suggestion.total,
                )
            case NotificationKind.DRAFT_SHARED:
                assert message.draft is not None
                payload = DraftSharedNotification(
                    kind=message.kind, draft_id=message.draft.id, draft_title=message.draft.title
                )
            case NotificationKind.STAFF_BUILD_SUBMITTED:
                assert build is not None
                payload = StaffSubmissionNotification(kind=message.kind, build=build)
            case NotificationKind.RECORD_GAINED:
                assert build is not None
                payload = RecordGainedNotification(kind=message.kind, build=build, records=records)
            case NotificationKind.RECORD_ALIAS_CHANGED:
                assert message.transition is not None
                payload = RecordAliasNotification(kind=message.kind, transition=message.transition, records=records)
            case NotificationKind.RECORD_RETIRED:
                payload = RecordRetiredNotification(kind=message.kind, records=records)
            case NotificationKind.CASE_UPDATE | NotificationKind.STAFF_CASE_REPLY:
                assert build is not None and case_entry is not None
                payload = CaseNotification(kind=message.kind, build=build, entry=case_entry)
        return cls(
            id=entry.id,
            revision=entry.revision,
            created_at=entry.created_at.to_stdlib(),
            read_at=None if entry.read_at is None else entry.read_at.to_stdlib(),
            href=message.href,
            payload=payload,
        )


class InboxPage(BaseModel):
    """One inbox page. unread_count covers the whole inbox, whatever the filter."""

    model_config = ConfigDict(extra="forbid")

    items: list[InboxNotificationDetail]
    total: int
    next: PageAnchor | None
    prev: PageAnchor | None
    unread_count: int

    @classmethod
    def from_domain(cls, inbox: Inbox) -> InboxPage:
        page = inbox.page
        return cls(
            items=[InboxNotificationDetail.from_domain(entry) for entry in page.items],
            total=page.total,
            next=None if page.next is None else PageAnchor.from_domain(page.next),
            prev=None if page.prev is None else PageAnchor.from_domain(page.prev),
            unread_count=inbox.unread_count,
        )
