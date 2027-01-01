"""Account-facing views of submitted builds and proposed edits."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Literal, Protocol
from uuid import UUID

from pydantic import JsonValue
from whenever import Instant

from squid.core.builds.domain.models import BuildKind, PublicBuildStatus
from squid.core.builds.domain.version_spec import VersionSpec
from squid.core.catalogue.domain.titles import CatalogueName


class SubmissionStatus(StrEnum):
    PENDING = "pending"
    CHANGES_REQUESTED = "changes_requested"
    """Staff asked the author to edit the build; their edit sends it back to review."""
    APPROVED = "approved"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    STALE = "stale"


@dataclass(frozen=True)
class SubmissionSummary:
    id: UUID
    build_id: int
    title: str | None
    kind: Literal["new_build", "edit"]
    status: SubmissionStatus
    submitted_at: datetime
    published: bool
    decided_revision: int | None


class ReviewView(StrEnum):
    """Which submissions a reviewer lists."""

    OPEN = "open"
    """Staff owe a decision or a reply."""
    AUTHOR = "author"
    """Staff asked for changes and the author has not made them."""
    DECIDED = "decided"


class ReviewReason(StrEnum):
    """What an open submission waits for."""

    REPLY = "reply"
    """Its author wrote or resubmitted last."""
    VOTE = "vote"
    DECISION = "decision"
    UNAPPLIED = "unapplied"
    """An edit whose vote has closed, though the edit was never applied."""


@dataclass(frozen=True, slots=True)
class ReviewedSubmission:
    submission: SubmissionSummary
    reason: ReviewReason | None
    """None unless staff owe the next step."""


@dataclass(frozen=True)
class SubmissionChange:
    """One changed field, with its JSON value before and after review.

    Both values are null where a reader may only know that it changed.
    """

    field: str
    before: JsonValue
    after: JsonValue

    @classmethod
    def between(cls, old: Mapping[str, JsonValue], new: Mapping[str, JsonValue]) -> tuple[SubmissionChange, ...]:
        """The fields that differ, treating every kind of empty answer as the same."""
        return tuple(
            cls(field, old.get(field), new.get(field))
            for field in dict.fromkeys((*old, *new))
            if old.get(field) != new.get(field) and (_given(old.get(field)) or _given(new.get(field)))
        )

    @classmethod
    def without_wording(cls, changes: Sequence[SubmissionChange]) -> tuple[SubmissionChange, ...]:
        """Blank the values of fields that hold someone's own words, names or files."""
        return tuple(cls(change.field, None, None) if change.field in _WORDING else change for change in changes)


_WORDING = frozenset(
    {
        "command_to_get_to_build",
        "comment",
        "completion_evidence",
        "coordinates",
        "credits",
        "description",
        "display_name",
        "draft_files",
        "iteration_note",
        "links",
        "media",
        "schematics",
        "server_ip",
    }
)


def _given(value: JsonValue) -> bool:
    return value is not None and value is not False and value not in ("", [], {})


def reviewed_submission(
    facts: dict[str, JsonValue], snapshot: dict[str, JsonValue]
) -> tuple[dict[str, JsonValue], tuple[SubmissionChange, ...]]:
    """Compare only owner-visible fields recorded by this version of the snapshot."""
    build = snapshot.get("build")
    if not isinstance(build, dict):
        return {}, ()
    reviewed = {
        key: build[key]
        for key in (
            "category",
            "display_name",
            "description",
            "reported_volume",
            "reported_volume_approximate",
            "dimensions_approximate",
            "completion_time",
        )
        if key in build
    }
    if "version_spec" in facts and "release_declaration" in build:
        reviewed["version_spec"] = VersionSpec.from_legacy(build["release_declaration"]).model_dump(mode="json")
    elif "version_spec" in facts and "version_spec" in build:
        reviewed["version_spec"] = build["version_spec"]
    details = snapshot.get("doors") or snapshot.get("entrances") or snapshot.get("extenders")
    if not isinstance(details, dict):
        details = {}
    for key in (
        "orientation",
        "extension_length",
        "extender_type",
        "extension_time",
        "retraction_time",
        "extension_reset_time",
        "retraction_reset_time",
        "normal_opening_time",
        "normal_closing_time",
        "visible_opening_time",
        "visible_closing_time",
        "opening_reset_time",
        "closing_reset_time",
    ):
        for field in (key, f"{key}_approximate"):
            if field in details:
                reviewed[field] = details[field]
    for source, prefix in ((build, ""), (details, "door_")):
        sides = ("width", "height", "depth")
        if any(prefix + side in source for side in sides):
            reviewed[prefix + "dimensions"] = {side: source.get(prefix + side) for side in sides}
    changes = []
    for key, value in reviewed.items():
        before = facts.get(key)
        if key == "category" and isinstance(before, str) and isinstance(value, str):
            # Snapshots and older submissions capitalise the kind.
            before, value = BuildKind(before).value, BuildKind(value).value
        if key.endswith("_approximate"):
            before, value = bool(before), bool(value)
        if before != value:
            changes.append(SubmissionChange(key, before, value))
    return reviewed, tuple(changes)


@dataclass(frozen=True)
class SubmissionDetail:
    submission: SubmissionSummary
    base_revision: int | None
    vote_session_id: int | None
    facts: dict[str, JsonValue]
    review_revision: int | None
    reviewed_facts: dict[str, JsonValue]
    can_approve: bool = False
    can_reject: bool = False
    comment: str | None = None
    changes: tuple[SubmissionChange, ...] = ()
    """Proposed edits or differences between submitted facts and the reviewed snapshot."""
    as_voter: bool = False
    """Whether the viewer may read this only because its review vote is open."""
    source_deleted: bool = False
    """Whether this new build was read from Discord messages that have all been deleted."""


@dataclass(frozen=True)
class PortfolioBuild:
    """A published build an account submitted or is credited on, with its credit roles."""

    build_id: int
    catalogue_name: CatalogueName
    given_name: str | None
    roles: tuple[str, ...]
    status: PublicBuildStatus = PublicBuildStatus.UNKNOWN
    details_need_verification: bool = False


@dataclass(frozen=True, slots=True)
class SubmissionListFilters:
    statuses: tuple[SubmissionStatus, ...] = ()


ALL_SUBMISSIONS = SubmissionListFilters()
ACTIVE_SUBMISSIONS = SubmissionListFilters((SubmissionStatus.CHANGES_REQUESTED, SubmissionStatus.PENDING))
COMPLETED_SUBMISSIONS = SubmissionListFilters(
    tuple(s for s in SubmissionStatus if s not in ACTIVE_SUBMISSIONS.statuses)
)


class SubmissionReviewRepository(Protocol):
    async def target(self, submission_id: UUID, account_id: int) -> tuple[int, int | None] | None: ...

    async def cancel_pending(self, submission_id: UUID, account_id: int) -> SubmissionStatus: ...

    async def abandoned(self, *, limit: int) -> tuple[int, ...]: ...

    async def cancel_abandoned(self, build_id: int) -> bool: ...

    async def request_changes(self, build_id: int) -> bool: ...

    async def request_edit_changes(self, submission_id: UUID, now: Instant) -> bool: ...

    async def reject_edit_changes(self, submission_id: UUID) -> int | None: ...
