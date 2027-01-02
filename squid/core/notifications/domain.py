"""Describe who receives event notifications and how they are delivered.

A subscription follows a creator, a record title, or a filter selecting records.
A matching event produces recipient-specific candidates. Account consent and
channel preferences determine which candidates become stored notifications.
Each stored notification supplies the same message data to the web inbox and,
when enabled, a separate Discord DM delivery.

A source key identifies one event-derived notification for one account, so event
retries can reuse it. A delivery claim temporarily reserves one DM for a sender;
it carries the message snapshot and identifiers needed to report that attempt's
result without overwriting a newer claim.
"""

import re
from collections.abc import Collection, Iterable, Mapping
from dataclasses import asdict, dataclass, replace
from decimal import Decimal
from enum import StrEnum
from typing import cast, override
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue, PositiveInt
from pydantic import ValidationError as SchemaValidationError
from whenever import Instant

from squid.core.builds.domain.models import BuildKind, PublicBuildStatus
from squid.core.builds.domain.opening_filter import ANY_DOOR_OPENING, DoorOpeningFilter
from squid.core.builds.domain.titles import format_build_category
from squid.core.builds.models import Build
from squid.core.catalogue.domain.titles import CatalogueName, FormattedTitle, StoredTitleTerm
from squid.core.conversations.domain import EventKind
from squid.core.errors import DataIntegrityError, ValidationError
from squid.core.filters import MatchMode
from squid.core.i18n import tr
from squid.core.records.domain.categories import CategoryIdentity, DoorShape
from squid.core.records.domain.events import FrontierGain
from squid.core.records.domain.models import (
    DOOR_SIZE_PATTERN,
    RECORD_KINDS,
    RELEASE_KEY,
    RecordCriterion,
    RecordVersionShortcut,
)
from squid.core.validation import BelowMinimum, BelowMinimumParams, FieldErrorCode, SimpleIssue
from squid.core.versions.domain import Edition
from squid.core.vocabulary import BUILD_KINDS, RECORD_CRITERIA, VERSION_SCOPES
from squid_i18n import Text, md_tr

# `all_time`, an alias name or a release ID; alias names follow record_version_aliases_name_check.
RECORD_SCOPE_PATTERN = re.compile(rf"[a-z][a-z0-9_-]{{0,63}}|{RELEASE_KEY.pattern}")


class SubscriptionKind(StrEnum):
    """Durable subject types an account may follow."""

    CREATOR = "creator"
    RECORD = "record"
    RECORD_FILTER = "record_filter"
    BUILD_SEARCH = "build_search"


class NotificationKind(StrEnum):
    """Inbox and delivery message categories."""

    BUILD_CONFIRMED = "build_confirmed"
    BUILD_DENIED = "build_denied"
    SEARCH_MATCH = "search_match"
    CREATOR_BUILD_CONFIRMED = "creator_build_confirmed"
    SUGGESTION_RESOLVED = "suggestion_resolved"
    DRAFT_SHARED = "draft_shared"
    RECORD_GAINED = "record_gained"
    RECORD_ALIAS_CHANGED = "record_alias_changed"
    RECORD_RETIRED = "record_retired"
    STAFF_BUILD_SUBMITTED = "staff_build_submitted"
    CASE_UPDATE = "case_update"
    """Staff wrote to the recipient about their submission, or decided an edit or asked for changes."""
    STAFF_CASE_REPLY = "staff_case_reply"
    """A submitter wrote to staff."""


STAFF_KINDS = frozenset({NotificationKind.STAFF_BUILD_SUBMITTED, NotificationKind.STAFF_CASE_REPLY})
"""Kinds only current staff may read; losing staff access hides them."""
CASE_KINDS = frozenset({NotificationKind.CASE_UPDATE, NotificationKind.STAFF_CASE_REPLY})


@dataclass(frozen=True, slots=True)
class NotificationSource:
    """Identify the event and notification kind before choosing its recipient.

    `key_for` adds the account ID to make the source key used for deduplication.
    Record-gain notifications also include the build ID because one record-run
    event can produce separate messages for several builds. Account merges use
    the same construction when moving a message to the surviving recipient.
    """

    event_id: int
    kind: NotificationKind
    build_id: int | None = None

    def __post_init__(self) -> None:
        if self.kind is NotificationKind.RECORD_GAINED and (
            isinstance(self.build_id, bool) or not isinstance(self.build_id, int)
        ):
            msg = "A record notification source key cannot be validated without its build identifier."
            raise DataIntegrityError(msg)

    def key_for(self, account_id: int) -> str:
        """Construct the canonical recipient-bound idempotency key."""
        if self.kind is NotificationKind.RECORD_GAINED:
            return f"event:{self.event_id}:record-build:{self.build_id}:account:{account_id}"
        label = {
            NotificationKind.STAFF_BUILD_SUBMITTED: "staff",
            NotificationKind.BUILD_CONFIRMED: "owner",
            NotificationKind.BUILD_DENIED: "owner",
            NotificationKind.CREATOR_BUILD_CONFIRMED: "creator",
            NotificationKind.SEARCH_MATCH: "search",
            NotificationKind.SUGGESTION_RESOLVED: "suggestion",
            NotificationKind.DRAFT_SHARED: "draft-editor",
            NotificationKind.RECORD_ALIAS_CHANGED: "record-alias",
            NotificationKind.RECORD_RETIRED: "record-retired",
            NotificationKind.CASE_UPDATE: "case",
            NotificationKind.STAFF_CASE_REPLY: "staff-case",
        }[self.kind]
        return f"event:{self.event_id}:{label}:{account_id}"

    @classmethod
    def parse(
        cls,
        source_key: str,
        *,
        event_id: int,
        kind: NotificationKind,
        account_id: int,
        payload: Mapping[str, object],
    ) -> NotificationSource:
        """Validate the key against its event, payload, and owner before changing its recipient."""
        build_id = payload.get("build_id") if kind is NotificationKind.RECORD_GAINED else None
        source = cls(event_id, kind, build_id=cast(int | None, build_id))
        if source_key != source.key_for(account_id):
            msg = "A notification source key does not match its kind, event, payload, and recipient."
            raise DataIntegrityError(msg, context={"source_key": source_key})
        return source


@dataclass(frozen=True, slots=True)
class NotifiedBuild:
    """A build named by a notification, with its current names when available."""

    id: int
    catalogue_name: CatalogueName | None = None
    given_name: str | None = None
    status: PublicBuildStatus = PublicBuildStatus.UNKNOWN

    @classmethod
    def snapshot(cls, build: Build) -> dict[str, object]:
        title = format_build_category(build)
        name = cls(
            build.id,
            title.catalogue_name,
            title.catalogue_name.distinct(build.display_name),
            PublicBuildStatus.from_status(build.submission_status),
        )
        return {"build_snapshot": asdict(name), "build_title_parts": title.parts()}


@dataclass(frozen=True, slots=True)
class NotifiedDraft:
    """A draft the recipient was invited to edit, named as it was at the invitation."""

    id: UUID
    title: str | None = None


@dataclass(frozen=True, slots=True)
class NotifiedEntry:
    """A message or decision from a case conversation, as the recipient may see it."""

    event: EventKind | None = None
    """The decision, or None for a message."""
    author: str | None = None
    """None when a staff member signed as Staff."""
    body: str | None = None
    reasons: tuple[str, ...] = ()
    """Reason codes from `REASONS`."""


@dataclass(frozen=True, slots=True)
class NotifiedRecord:
    """A record named by a notification, with its title when the notification was created."""

    id: int
    catalogue_name: CatalogueName | None
    historical_label: str | None = None
    frontier_gains: tuple[FrontierGain, ...] = ()
    edition: Edition = "Java"
    version_id: int | None = None
    """The release a link opens, or None for all-time."""
    build_kind: str | None = None
    """Null in notifications stored before records named it."""

    @property
    def title(self) -> str:
        return self.catalogue_name.inline if self.catalogue_name is not None else self.historical_label or ""

    @property
    def href(self) -> str:
        path = f"/records/{self.edition.lower()}/{self.id}"
        return path if self.version_id is None else f"{path}?version={self.version_id}"


class _StoredRecord(BaseModel):
    title_parts: list[StoredTitleTerm] | None = None
    model_config = ConfigDict(extra="ignore")
    record_id: int
    catalogue_name: CatalogueName | None = None
    title: str | None = None
    frontier_gains: tuple[FrontierGain, ...] = ()
    # Payloads written before records named their edition were all but certainly Java; the
    # record page redirects a link with the wrong edition anyway.
    edition: Edition = "Java"
    version_id: int | None = None
    build_kind: str | None = None


@dataclass(frozen=True, slots=True)
class NotifiedSuggestion:
    """A settled suggestion about a creator, and how many of the things it asked for were approved."""

    id: int
    name: str
    approved: int
    total: int


@dataclass(frozen=True, slots=True)
class ReleaseTransition:
    edition: Edition
    alias: str
    previous: str
    current: str


class _StoredPayload(BaseModel):
    suggestion: NotifiedSuggestion | None = None
    submission_id: UUID | None = None
    transition: ReleaseTransition | None = None
    model_config = ConfigDict(extra="ignore", strict=False)
    build_id: PositiveInt | None = Field(default=None, strict=True)
    build_snapshot: NotifiedBuild | None = None
    build_title_parts: list[StoredTitleTerm] | None = None
    records: list[_StoredRecord] = Field(default_factory=list)
    account_ids: list[UUID] = Field(default_factory=list)
    draft_id: UUID | None = None
    draft_title: str | None = None
    entry: NotifiedEntry | None = None


@dataclass(frozen=True, slots=True)
class NotificationMessage:
    """What one stored notification says, parsed from its persisted payload.

    Record kinds list at least one record. A gain leaves out records implied by a broader one
    gained with them; see `headline_records`. `account_ids` lists the followed creators of a
    `CREATOR_BUILD_CONFIRMED` build. Case kinds carry their entry, and an outcome carries the
    staff decision behind it, if any.
    """

    kind: NotificationKind
    build: NotifiedBuild | None = None
    records: tuple[NotifiedRecord, ...] = ()
    account_ids: tuple[UUID, ...] = ()
    draft: NotifiedDraft | None = None
    suggestion: NotifiedSuggestion | None = None
    entry: NotifiedEntry | None = None

    submission_id: UUID | None = None
    transition: ReleaseTransition | None = None

    @classmethod
    def from_payload(
        cls, kind: NotificationKind, payload: Mapping[str, object], builds: Mapping[int, NotifiedBuild] | None = None
    ) -> NotificationMessage:
        """Parse a stored payload, raising DataIntegrityError when it lacks what its kind requires."""
        try:
            stored = _StoredPayload.model_validate(payload)
        except SchemaValidationError as error:
            msg = "A stored notification payload is malformed."
            raise DataIntegrityError(msg, context={"kind": kind.value}) from error
        names_draft = kind is NotificationKind.DRAFT_SHARED
        names_build = kind not in {
            NotificationKind.RECORD_ALIAS_CHANGED,
            NotificationKind.RECORD_RETIRED,
            NotificationKind.DRAFT_SHARED,
            NotificationKind.SUGGESTION_RESOLVED,
        }
        lists_records = kind in {
            NotificationKind.RECORD_ALIAS_CHANGED,
            NotificationKind.RECORD_GAINED,
            NotificationKind.RECORD_RETIRED,
        }
        if (
            names_build != (stored.build_id is not None)
            or (stored.build_snapshot is not None and stored.build_snapshot.id != stored.build_id)
            or (kind is NotificationKind.SUGGESTION_RESOLVED) != (stored.suggestion is not None)
            or names_draft != (stored.draft_id is not None)
            or (kind is NotificationKind.RECORD_ALIAS_CHANGED) != (stored.transition is not None)
            or lists_records != bool(stored.records)
            or any(record.catalogue_name is None and record.title is None for record in stored.records)
            or (kind in CASE_KINDS and stored.entry is None)
        ):
            msg = "A stored notification payload does not match its kind."
            raise DataIntegrityError(msg, context={"kind": kind.value})
        build = stored.build_snapshot
        if build is not None and stored.build_title_parts:
            build = replace(build, catalogue_name=FormattedTitle.from_parts(stored.build_title_parts).render())
        if stored.build_id is not None:
            if builds is not None:
                build = builds.get(stored.build_id)
            if build is None:
                build = NotifiedBuild(stored.build_id)
        records = tuple(
            NotifiedRecord(
                record.record_id,
                FormattedTitle.from_parts(record.title_parts).render() if record.title_parts else record.catalogue_name,
                record.title if record.catalogue_name is None else None,
                record.frontier_gains,
                record.edition,
                record.version_id,
                record.build_kind,
            )
            for record in stored.records
        )
        return cls(
            kind,
            build=build,
            suggestion=stored.suggestion,
            draft=None if stored.draft_id is None else NotifiedDraft(stored.draft_id, stored.draft_title),
            records=records,
            account_ids=tuple(stored.account_ids),
            entry=stored.entry,
            submission_id=stored.submission_id,
            transition=stored.transition,
        )

    @property
    def href(self) -> str | None:
        """The site path this message leads to: its draft, its build, or its only record."""
        if self.suggestion is not None:
            return f"/me/requests?tab=people&suggestion={self.suggestion.id}"
        if self.draft is not None:
            return f"/drafts/{self.draft.id}"
        if self.submission_id is not None:
            return f"/submissions/{self.submission_id}"
        if self.build is not None:
            return f"/builds/{self.build.id}"
        if len(self.records) == 1:
            return self.records[0].href
        return None


@dataclass(frozen=True, slots=True)
class InboxVisibility:
    """The notification kinds one authenticated inbox request may observe."""

    include_staff: bool = False


DEFAULT_INBOX_VISIBILITY = InboxVisibility()


@dataclass(frozen=True, slots=True)
class NotificationCandidate:
    """A possible notification whose recipient preferences have not yet been checked."""

    account_id: int
    source_key: str
    kind: NotificationKind
    payload: Mapping[str, object]
    subscription_ids: tuple[int, ...] | None = None


@dataclass(frozen=True, slots=True)
class NotificationPreferences:
    """An account's notification channel switches."""

    account_id: int
    web_enabled: bool = False
    dm_enabled: bool = False
    dm_suspended_at: Instant | None = None
    revision: int = 0


@dataclass(frozen=True, slots=True)
class TagPredicate:
    """A required build tag, optionally with an exact typed value."""

    tag_id: int
    operator: str = "present"
    value: str | int | float | bool | None = None

    def __post_init__(self) -> None:
        if self.tag_id < 1:
            raise ValidationError(
                tr(t"notifications-tag-id-positive = tag_id must be positive"),
                issues=(BelowMinimum(field="tag_id", params=BelowMinimumParams(minimum=1)),),
            )
        if self.operator not in {"present", "exact"}:
            raise ValidationError(
                tr(t"notifications-tag-predicate-operator = tag predicate operator must be 'present' or 'exact'"),
                issues=(SimpleIssue(field="operator", code=FieldErrorCode.UNKNOWN_OPTION),),
            )
        if self.operator == "present" and self.value is not None:
            raise ValidationError(
                tr(t"notifications-presence-predicates-include = presence predicates cannot include a value"),
                issues=(SimpleIssue(field="value", code=FieldErrorCode.INCOMPATIBLE_FIELDS),),
            )
        if self.operator == "exact" and self.value is None:
            raise ValidationError(
                tr(t"notifications-exact-predicate-value-required = exact predicates require a value"),
                issues=(SimpleIssue(field="value", code=FieldErrorCode.REQUIRED),),
            )

    @override
    def __eq__(self, other: object) -> bool:
        if not isinstance(other, TagPredicate):
            return NotImplemented
        # JSONB distinguishes booleans from numbers, while Python equates True and 1.
        return (
            self.tag_id == other.tag_id
            and self.operator == other.operator
            and isinstance(self.value, bool) == isinstance(other.value, bool)
            and self.value == other.value
        )

    def matches(self, tags: Mapping[int, Decimal | str | bool | None]) -> bool:
        """Match a stored tag, distinguishing a valueless tag from an absent one."""
        if self.tag_id not in tags:
            return False
        if self.operator == "present":
            return True
        stored = tags[self.tag_id]
        if isinstance(stored, Decimal):
            if self.value is None or isinstance(self.value, bool):
                return False
            try:
                return stored == Decimal(str(self.value))
            except ArithmeticError:
                return False
        if isinstance(stored, bool):
            return stored is self.value
        return isinstance(stored, str) and stored == self.value

    def summary(self, tag_name: str | None) -> Text:
        """Describe the predicate, naming the tag by ID when its name is unknown."""
        tag_id, value = self.tag_id, self.value
        name = tag_name or tr(t"notifications-filter-unknown-tag = Tag #{tag_id!s}")
        if self.operator == "present":
            return tr(t"notifications-filter-tagged = Tagged {name}")
        return tr(t"notifications-filter-tag-value = {name}: {value!s}")

    def as_dict(self) -> dict[str, JsonValue]:
        """Return the tag ID, operator, and optional value for persistence."""
        result: dict[str, JsonValue] = {"tag_id": self.tag_id, "operator": self.operator}
        if self.value is not None:
            result["value"] = self.value
        return result


@dataclass(frozen=True, slots=True)
class RecordSubscriptionFilter:
    """Conditions for following record gains.

    Empty fields impose no restriction. Nonempty fields must all match; values
    within each field are alternatives, and tag_match defaults to requiring every tag predicate.
    `door_sizes` are door openings as record categories spell them, so they only
    match doors.
    """

    build_kinds: frozenset[str] = frozenset()
    criteria: frozenset[str] = frozenset()
    version_scopes: frozenset[str] = frozenset()
    door_sizes: frozenset[str] = frozenset()
    tags: tuple[TagPredicate, ...] = ()
    tag_match: MatchMode = MatchMode.ALL
    opening: DoorOpeningFilter = ANY_DOOR_OPENING

    def __post_init__(self) -> None:
        if self.opening.is_any and not any(
            (self.build_kinds, self.criteria, self.version_scopes, self.door_sizes, self.tags)
        ):
            raise ValidationError(
                tr(t"notifications-record-filter-predicate-limit = a record filter must contain at least one predicate")
            )
        _validate_values(self.build_kinds, RECORD_KINDS, "build kind")
        _validate_values(self.criteria, RecordCriterion, "record criterion")
        invalid_versions = sorted(key for key in self.version_scopes if RECORD_SCOPE_PATTERN.fullmatch(key) is None)
        if invalid_versions:
            name, value = "record version", invalid_versions[0]
            raise ValidationError(md_tr(t"notifications-domain-unsupported = unsupported {name}: {value}"))
        if invalid := sorted(size for size in self.door_sizes if not re.fullmatch(DOOR_SIZE_PATTERN, size)):
            name, value = "door size", invalid[0]
            raise ValidationError(md_tr(t"notifications-domain-unsupported = unsupported {name}: {value}"))
        object.__setattr__(
            self, "version_scopes", frozenset(str(int(key)) if key.isdecimal() else key for key in self.version_scopes)
        )
        if self.door_sizes:
            # Record categories omit unit depth. Keep the height in a size such as 3x1.
            sizes = frozenset(size.removesuffix("x1") if size.count("x") == 2 else size for size in self.door_sizes)
            object.__setattr__(self, "door_sizes", sizes)
        if (self.door_sizes or not self.opening.is_any) and self.build_kinds - {"door"}:
            raise ValidationError(
                tr(t"notifications-record-filter-door-sizes = door sizes can only be combined with doors")
            )
        if len({predicate.tag_id for predicate in self.tags}) != len(self.tags):
            raise ValidationError(
                tr(
                    t"notifications-record-filter-single-predicate = record filters may "
                    t"contain only one predicate per tag"
                )
            )
        if len(self.tags) < 2:
            object.__setattr__(self, "tag_match", MatchMode.ALL)
        object.__setattr__(self, "tags", tuple(sorted(self.tags, key=lambda tag: tag.tag_id)))

    def matches(
        self,
        category: CategoryIdentity,
        criterion: str,
        version_keys: frozenset[str],
        tags: Mapping[int, Decimal | str | bool | None],
    ) -> bool:
        """Match one gained or retired record against the subscription."""
        if self.build_kinds and category.kind not in self.build_kinds:
            return False
        if self.criteria and criterion not in self.criteria:
            return False
        if self.version_scopes and self.version_scopes.isdisjoint(version_keys):
            return False
        if self.door_sizes or not self.opening.is_any:
            shape = category.shape
            if not isinstance(shape, DoorShape) or (self.door_sizes and shape.size not in self.door_sizes):
                return False
            if not self.opening.is_any:
                opening = shape.opening
                if opening is None or not self.opening.contains(opening):
                    return False
        return all(any(predicate.matches(tags) for predicate in group) for group in self.tag_match.groups(self.tags))

    def summary(self, tag_names: Mapping[int, str]) -> Text:
        """Describe the filter with the same labels as the record catalogue."""
        groups: list[Text] = []
        if self.build_kinds:
            groups.append(Text.join(", ", (BUILD_KINDS[BuildKind(kind)] for kind in sorted(self.build_kinds))))
        if self.criteria:
            groups.append(Text.join(", ", (RECORD_CRITERIA[RecordCriterion(key)] for key in sorted(self.criteria))))
        if self.version_scopes:
            scopes = (
                VERSION_SCOPES[RecordVersionShortcut(key)] if key in RecordVersionShortcut else key
                for key in sorted(self.version_scopes)
            )
            groups.append(Text.join(", ", scopes))
        if self.door_sizes:
            groups.append(Text.join(", ", sorted(self.door_sizes)))
        if not self.opening.is_any:
            groups.append(Text(self.opening.expression))
        groups.extend(
            Text.join(" / ", [predicate.summary(tag_names.get(predicate.tag_id)) for predicate in group])
            for group in self.tag_match.groups(self.tags)
        )
        return Text.join(" · ", groups)

    def as_dict(self) -> dict[str, JsonValue]:
        """Serialize the filter into a stable JSON shape."""
        value: dict[str, JsonValue] = {
            "build_kinds": [*sorted(self.build_kinds)],
            "base_titles": [*sorted(self.criteria)],
            "version_scopes": [*sorted(self.version_scopes)],
            "tags": [predicate.as_dict() for predicate in self.tags],
        }
        # Follows are deduplicated by comparing stored JSON, which predates door sizes.
        if self.tags and self.tag_match is MatchMode.ANY:
            value["tag_match"] = self.tag_match.value
        if self.door_sizes:
            value["door_sizes"] = [*sorted(self.door_sizes)]
        if not self.opening.is_any:
            value["opening"] = self.opening.expression
        return value

    @classmethod
    def from_dict(cls, value: Mapping[str, object]) -> RecordSubscriptionFilter:
        """Parse stored JSON, raising DataIntegrityError for invalid filter data."""
        raw_tags_value = value.get("tags", [])
        if not isinstance(raw_tags_value, list):
            raise DataIntegrityError(tr(t"notifications-tags-list = tags must be a list"))
        raw_tags = cast(list[object], raw_tags_value)
        tags: list[TagPredicate] = []
        for raw in raw_tags:
            if not isinstance(raw, dict):
                raise DataIntegrityError(tr(t"notifications-tag-predicates-objects = tag predicates must be objects"))
            raw_predicate = cast(dict[str, object], raw)
            tag_id = raw_predicate.get("tag_id")
            operator = raw_predicate.get("operator", "present")
            predicate_value = raw_predicate.get("value")
            if isinstance(tag_id, bool) or not isinstance(tag_id, int) or not isinstance(operator, str):
                raise DataIntegrityError(tr(t"notifications-domain-invalid-tag-predicate = invalid tag predicate"))
            if predicate_value is not None and not isinstance(predicate_value, (str, int, float, bool)):
                raise DataIntegrityError(tr(t"notifications-invalid-exact-tag-value = invalid exact tag value"))
            try:
                tags.append(TagPredicate(tag_id=tag_id, operator=operator, value=predicate_value))
            except ValidationError as error:
                raise DataIntegrityError(
                    tr(
                        t"notifications-persisted-tag-predicate = "
                        t"persisted tag predicate violates the notification contract"
                    )
                ) from error
        try:
            return cls(
                build_kinds=_string_set(value.get("build_kinds", []), "build_kinds"),
                criteria=_string_set(value.get("base_titles", []), "criteria"),
                version_scopes=_string_set(value.get("version_scopes", []), "version_scopes"),
                opening=DoorOpeningFilter.parse(str(value.get("opening", ""))),
                door_sizes=_string_set(value.get("door_sizes", []), "door_sizes"),
                tags=tuple(tags),
                tag_match=MatchMode(value.get("tag_match", "all")),
            )
        except ValueError as error:
            raise DataIntegrityError(
                tr(
                    t"notifications-persisted-record-filter = "
                    t"persisted record filter violates the notification contract"
                )
            ) from error


@dataclass(frozen=True, slots=True)
class SubscriptionTarget:
    """The subject or filter that identifies an equivalent follow within one account.

    A record follow names a title and the scope it watches: `all_time`, an alias such as
    `up_to_date`, which follows the alias's current release, or a release ID.
    """

    kind: SubscriptionKind
    creator_id: UUID | None = None
    record_id: int | None = None
    record_filter: RecordSubscriptionFilter | None = None
    record_scope: str | None = None
    search_query: str | None = None

    def __post_init__(self) -> None:
        if (self.record_id is None) != (self.record_scope is None) or (
            self.record_scope is not None and RECORD_SCOPE_PATTERN.fullmatch(self.record_scope) is None
        ):
            message = "A record follow requires a scope: all_time, an alias name or a release ID."
            raise ValidationError(message)
        if self.search_query is not None and (not self.search_query.strip() or len(self.search_query) > 400):
            raise ValidationError(tr(t"subscription-query-length = Use a search between 1 and 400 characters."))
        present = (
            self.creator_id is not None,
            self.record_id is not None,
            self.record_filter is not None,
            self.search_query is not None,
        )
        expected = (
            self.kind is SubscriptionKind.CREATOR,
            self.kind is SubscriptionKind.RECORD,
            self.kind is SubscriptionKind.RECORD_FILTER,
            self.kind is SubscriptionKind.BUILD_SEARCH,
        )
        if present != expected:
            message = (
                "A follow requires exactly its kind's subject: a creator ID, record ID, record filter or build search."
            )
            raise ValidationError(message)

    @staticmethod
    def require_unique(targets: Iterable[SubscriptionTarget]) -> None:
        seen: set[SubscriptionTarget] = set()
        for target in targets:
            if target in seen:
                message = "An equivalent follow is already enabled."
                raise ValidationError(message)
            seen.add(target)


@dataclass(frozen=True, slots=True)
class PendingNotificationDelivery:
    """A claimed Discord DM with its recipient and message snapshot.

    A sender passes this value back when reporting success or failure. The stored
    generation and claim_token must still match, so a slow sender cannot overwrite
    a later attempt or a delivery reassigned during an account merge.

    The generation changes on account merge; the token changes on each claim.
    The nonce is supplied to Discord and stays the same across ordinary retries,
    but changes when accounts merge. It does not guarantee exactly-once delivery.
    """

    id: int
    generation: int
    discord_id: int
    nonce: UUID
    claim_token: UUID
    attempts: int
    kind: NotificationKind
    payload: dict[str, object]
    dm_locale: str | None = None
    """Language of the recipient's Discord client when they last used the bot."""

    @property
    def message(self) -> NotificationMessage:
        return NotificationMessage.from_payload(self.kind, self.payload)


def _string_set(value: object, name: str) -> frozenset[str]:
    if not isinstance(value, list):
        raise DataIntegrityError(
            md_tr(t"notifications-list-nonempty-strings = {name} must be a list of non-empty strings")
        )
    items = cast(list[object], value)
    if not all(isinstance(item, str) and item for item in items):
        raise DataIntegrityError(
            md_tr(t"notifications-list-nonempty-strings = {name} must be a list of non-empty strings")
        )
    return frozenset(cast(str, item) for item in items)


def _validate_values(values: frozenset[str], allowed: Collection[str], name: str) -> None:
    value = min((key for key in values if key not in allowed), default=None)
    if value is not None:
        raise ValidationError(md_tr(t"notifications-domain-unsupported = unsupported {name}: {value}"))


@dataclass(frozen=True, slots=True)
class InboxListFilters:
    unread_only: bool = False


ALL_INBOX_ITEMS = InboxListFilters()
