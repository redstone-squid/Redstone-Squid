"""Versioned build edits with the existing build audit scope.

Conditional edits resolve tags before locking the build row.
Unconditional edits hold the lock throughout preparation to use the latest state.
The final revision and permission check, audit entry, and recoverable operation
outcome share one transaction. The row lock provides exclusion with every build
writer, including callers which also use the longer application lease.
"""

from dataclasses import dataclass
from typing import Protocol, cast
from uuid import UUID, uuid4

from pydantic import JsonValue
from whenever import Instant

from squid.core.builds.application.edit_values import DRAFT_FILE_EDIT, BuildState
from squid.core.builds.application.ports import BuildUnitOfWork
from squid.core.builds.application.services import BuildService
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.edit_policy import BuildEditDecision
from squid.core.builds.errors import BuildNotFoundError, BuildNotPublishedError
from squid.core.builds.models import Build
from squid.core.conversations.application import message_body
from squid.core.conversations.domain import EntryKind, EventKind, NewEntry, Subject
from squid.core.conversations.reasons import ReasonChoice, ReasonUse, check_reasons
from squid.core.edits.application import EditUnitOfWork
from squid.core.edits.domain import (
    EditCommand,
    EditValues,
    LatestRevision,
    PreparedEdit,
    Revision,
    RevisionConflictError,
    require_revision,
)
from squid.core.errors import (
    AccountRequiredError,
    AuthorizationError,
    InvalidStateError,
    ValidationError,
)
from squid.core.permissions.application.ports import PermissionUnitOfWork
from squid.core.permissions.application.services import PermissionService
from squid.core.permissions.domain.catalogue import BUILD_SUBMISSION_APPROVE, BUILD_SUBMISSION_REJECT
from squid.core.reports.domain import ReportKind, ReportStatus
from squid.core.settings.application.ports import SettingsUnitOfWork
from squid.core.settings.domain.runtime import RuntimeSettings
from squid.core.submissions.domain.build_edit import DraftFileEdit
from squid.core.submissions.errors import SubmissionNotPendingError
from squid.core.voting.domain import BuildEditVoteTarget, Thresholds, VoteSessionResult

BUILD_STATUS_EDIT = "build.status"

BUILD_EDIT = "build.fields"


class BuildEditUnitOfWork(BuildUnitOfWork, EditUnitOfWork, PermissionUnitOfWork, Protocol):
    pass


class BuildEditVoteWriter(Protocol):
    async def create_build_edit_session(
        self,
        *,
        author_account_id: int,
        thresholds: Thresholds,
        staff_review_at: Instant,
        target: BuildEditVoteTarget,
        submitter_account_id: int,
        revising: bool = False,
    ) -> int: ...


class BuildFieldsUnitOfWork(BuildEditUnitOfWork, SettingsUnitOfWork, Protocol):
    @property
    def votes(self) -> BuildEditVoteWriter: ...


@dataclass(frozen=True, slots=True, kw_only=True)
class PreparedBuildEdit(PreparedEdit):
    build: Build
    files: DraftFileEdit | None = None
    comment: str | None = None
    submission_id: UUID | None = None


class BuildFieldsEdit:
    def __init__(self, builds: BuildService, *, suggestions: bool = False) -> None:
        self._builds = builds
        self._suggestions = suggestions

    async def prepare(
        self,
        uow: BuildFieldsUnitOfWork,
        command: EditCommand,
        *,
        draft_owner_id: int | None = None,
        files: DraftFileEdit | None = None,
    ) -> PreparedBuildEdit:
        actor = uow.context.effective
        if actor.linked_account_id is None:
            raise AccountRequiredError
        if len(command.expected) != 1 or command.expected[0].target.kind != "build":
            raise ValidationError
        expected = command.expected[0]
        build_id = int(expected.target.key)
        if isinstance(expected, LatestRevision):
            # Latest-state edits must serialize preparation too, since their changes
            # and receipt are based on whichever version holds the lock first.
            current = await uow.builds.get_for_update(build_id)
            if current is None:
                raise BuildNotFoundError(build_id)
            expected = require_revision(expected, current.revision)
        build = await self._builds.get(build_id)
        if build is None:
            raise BuildNotFoundError(build_id)
        if build.revision != expected.value:
            raise RevisionConflictError(expected, build.revision)
        before = BuildState.of(build)
        requested = command.values.unpack()
        comment = requested.pop("comment", None)
        if comment is not None:
            if not isinstance(comment, str) or len(comment) > 1000:
                raise ValidationError
            comment = comment.strip() or None
        build = await self._builds.prepare_edit(build, before.edited(requested), suggestion=self._suggestions)
        current = await uow.builds.get_for_update(build_id)
        if current is None:
            raise BuildNotFoundError(build_id)
        require_revision(expected, current.revision)
        after = BuildState.of(build)
        if "version_spec" in requested and after.spec.version_spec is not None:
            requested["version_spec"] = cast(JsonValue, after.spec.version_spec.to_json())
        changes = before.changes_to(after)
        if files is not None:
            requested["draft_files"] = DRAFT_FILE_EDIT.dump_python(files, mode="json")
            changes = (*changes, ("draft_files", None, requested["draft_files"]))
        changed = {key for key, _, _ in changes}
        if files is not None or "category" in changed:
            await self._builds.require_schematic(uow, build, files)
        nominated = await uow.builds.nominated_creators(build.credits) if "credits" in changed else {}
        decision = await self._builds.edit_decision(current, changed, uow=uow)
        suggestion = (
            self._suggestions
            and decision is BuildEditDecision.DENY
            and current.submission_status is BuildStatus.APPROVED
            and not current.is_maintainer(actor.linked_account_id)
        )
        if suggestion:
            decision = BuildEditDecision.REVIEW
        if decision is BuildEditDecision.DENY or (decision is BuildEditDecision.REVIEW and command.purpose != "edit"):
            raise AuthorizationError(public_context={"fields": sorted(changed)})
        if decision is BuildEditDecision.REVIEW:
            settings = RuntimeSettings.model_validate(await uow.settings.runtime(RuntimeSettings()))
            submitter = draft_owner_id or actor.linked_account_id
            # An edit staff sent back for changes is revised in place, keeping its conversation.
            sent_back = await uow.conversations.sent_back_edit(build_id, submitter)
            revised = None if sent_back is None else sent_back.submission_id
            submission_id = revised or uuid4()
            vote_id = await uow.votes.create_build_edit_session(
                author_account_id=actor.linked_account_id,
                submitter_account_id=submitter,
                thresholds=settings.build_vote_thresholds,
                staff_review_at=settings.build_vote_staff_review_at(Instant.now()),
                target=BuildEditVoteTarget(
                    build_id,
                    expected.value,
                    requested,
                    changes,
                    comment=comment,
                    public_suggestion=suggestion,
                    submission_id=submission_id,
                ),
                revising=revised is not None,
            )
            if revised is not None:
                await uow.conversations.append(
                    Subject(build_id, revised),
                    NewEntry(
                        kind=EntryKind.EVENT,
                        event=EventKind.RESUBMITTED,
                        author_account_id=submitter,
                        revision=expected.value,
                    ),
                )
            return PreparedBuildEdit(
                before.values(),
                before.values(),
                final=True,
                review_vote_id=vote_id,
                submission_id=submission_id,
                build=build,
                revisions=(expected,),
            )
        return PreparedBuildEdit(
            before.values(),
            EditValues.of(after.document() | {"draft_files": requested["draft_files"]}) if files else after.values(),
            files=files,
            comment=comment,
            final=files is not None
            or changed == {"details_verified"}
            # Restoring the old credits would leave the account linked.
            or bool(nominated and current.submission_status is BuildStatus.APPROVED)
            or bool(changed & {"category", "new_community_tags"}),
            build=build,
            revisions=(expected,),
        )

    async def apply(
        self, uow: BuildEditUnitOfWork, command: EditCommand, prepared: PreparedEdit
    ) -> tuple[Revision, ...]:
        actor = uow.context.effective
        assert isinstance(prepared, PreparedBuildEdit)
        assert actor.linked_account_id is not None
        async with uow.builds.editing(
            actor=actor.linked_account_id,
            source="versioned_editor",
            comment=prepared.comment,
            correlation_kind="edit_operation",
            correlation_id=str(command.operation_id),
        ):
            await self._builds.write_edit(uow, prepared.build, actor.linked_account_id)
            if prepared.files is not None:
                await uow.builds.apply_files(prepared.build, prepared.files, actor.linked_account_id)
        await uow.conversations.record_edit(prepared.build, actor.linked_account_id)
        return (Revision(command.expected[0].target, prepared.build.revision),)


class BuildReviewVotes(Protocol):
    async def decide_build_review(self, build_id: int, result: VoteSessionResult) -> None: ...


class BuildReportCloser(Protocol):
    async def resolve_build(
        self, build_id: int, kind: ReportKind | None, status: ReportStatus, reviewer_id: int
    ) -> object: ...


class BuildReviewUnitOfWork(BuildEditUnitOfWork, Protocol):
    @property
    def catalogue_reports(self) -> BuildReportCloser: ...

    @property
    def votes(self) -> BuildReviewVotes: ...


@dataclass(frozen=True, slots=True, kw_only=True)
class PreparedStatusEdit(PreparedBuildEdit):
    event: EventKind
    take_down: bool = False
    reasons: tuple[ReasonChoice, ...] = ()
    message: str | None = None


class BuildStatusEdit:
    """Review a pending build, take a published one down, or reverse a review at its recorded revision.

    Values are `submission_status`, and optionally `reasons` (a list of `ReasonChoice`) and a
    `message` for the build's maintainers. Only rejections and take-downs give reasons.
    `take_down` says that a rejection means a published build, so a late review never unpublishes
    one, and closes the build's open reports as actioned. A build in any other status raises
    SubmissionNotPendingError or BuildNotPublishedError. The decision is written to the build's
    conversation. Undoing a review or a take-down returns the build to pending, so it is reviewed again.
    """

    def __init__(self, permissions: PermissionService) -> None:
        self._permissions = permissions

    async def prepare(self, uow: BuildReviewUnitOfWork, command: EditCommand) -> PreparedStatusEdit:
        actor = uow.context.effective
        if actor.linked_account_id is None:
            raise AccountRequiredError
        if len(command.expected) != 1 or command.expected[0].target.kind != "build":
            raise ValidationError
        values = command.values.unpack()
        raw_reasons = values.pop("reasons", [])
        message = values.pop("message", None)
        take_down = values.pop("take_down", False)
        if not isinstance(take_down, bool):
            raise ValidationError
        if values.keys() != {"submission_status"} or not isinstance(raw_reasons, list):
            raise ValidationError
        if message is not None and not isinstance(message, str):
            raise ValidationError
        try:
            status = BuildStatus(values["submission_status"])
            choices = [ReasonChoice.model_validate(reason) for reason in raw_reasons]
        except (ValueError, TypeError) as error:
            raise ValidationError from error
        build_id = int(command.expected[0].target.key)
        build = await uow.builds.get_for_update(build_id)
        if build is None:
            raise BuildNotFoundError(build_id)
        expected = require_revision(command.expected[0], build.revision)
        previous = build.submission_status
        message = message_body(message)
        if command.purpose == "undo":
            if status is not BuildStatus.PENDING or previous not in (BuildStatus.APPROVED, BuildStatus.REJECTED):
                raise InvalidStateError
            decision, event = previous, EventKind.REOPENED
        else:
            reviewing = previous is BuildStatus.PENDING and status in (BuildStatus.APPROVED, BuildStatus.REJECTED)
            if take_down and (previous is not BuildStatus.APPROVED or status is not BuildStatus.REJECTED):
                raise BuildNotPublishedError(build_id)
            if not take_down and not reviewing:
                raise SubmissionNotPendingError
            decision = status
            event = EventKind.APPROVED if status is BuildStatus.APPROVED else EventKind.REJECTED
        if event is EventKind.REJECTED:
            use = ReasonUse.TAKE_DOWN if take_down else ReasonUse.REJECT
            reasons = check_reasons(choices, use, message, category=build.category)
        elif choices or (event is EventKind.REOPENED and message):
            raise ValidationError
        else:
            reasons = ()
        permission = BUILD_SUBMISSION_APPROVE if decision is BuildStatus.APPROVED else BUILD_SUBMISSION_REJECT
        await self._permissions.require(actor, permission, uow=uow)
        assert previous is not None
        return PreparedStatusEdit(
            EditValues.of({"submission_status": previous.value}),
            EditValues.of({"submission_status": status.value}),
            revisions=(expected,),
            build=build,
            event=event,
            take_down=take_down,
            reasons=reasons,
            message=message,
        )

    async def apply(
        self, uow: BuildReviewUnitOfWork, command: EditCommand, prepared: PreparedEdit
    ) -> tuple[Revision, ...]:
        actor = uow.context.effective
        assert isinstance(prepared, PreparedStatusEdit)
        assert actor.linked_account_id is not None
        async with uow.builds.editing(
            actor=actor.linked_account_id,
            source="versioned_review",
            operation="moderation",
            correlation_kind="edit_operation",
            correlation_id=str(command.operation_id),
        ):
            status = BuildStatus(prepared.after.unpack()["submission_status"])
            if prepared.before.unpack()["submission_status"] == BuildStatus.PENDING:
                # A decision on a pending build ends its review vote with the same result.
                await uow.votes.decide_build_review(
                    prepared.build.id,
                    VoteSessionResult.APPROVED if status is BuildStatus.APPROVED else VoteSessionResult.DENIED,
                )
            await uow.builds.set_status(prepared.build, status)
        if prepared.take_down:
            await uow.catalogue_reports.resolve_build(
                prepared.build.id, None, ReportStatus.ACTIONED, actor.linked_account_id
            )
        await uow.conversations.append(
            Subject(prepared.build.id),
            NewEntry(
                kind=EntryKind.EVENT,
                event=prepared.event,
                author_account_id=actor.linked_account_id,
                from_staff=True,
                body=prepared.message,
                reasons=prepared.reasons,
                revision=prepared.build.revision,
            ),
        )
        return (Revision(command.expected[0].target, prepared.build.revision),)
