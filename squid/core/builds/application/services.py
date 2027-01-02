"""Application services for build submission and editing."""

from collections.abc import Collection, Sequence
from contextlib import nullcontext
from dataclasses import replace
from functools import cache
from uuid import UUID

from squid.core.actors import Actor, WorkerActor
from squid.core.builds.application.edit_answers import BuildAnswers
from squid.core.builds.application.edit_values import DRAFT_FILE_EDIT, BuildState
from squid.core.builds.application.ports import (
    BuildLockManager,
    BuildUnitOfWork,
)
from squid.core.builds.application.queries import visible_builds
from squid.core.builds.application.restrictions import RestrictionReader
from squid.core.builds.application.tags import BuildTagResolver, apply_build_tags, replace_showcase_tags
from squid.core.builds.domain import BuildSpec, BuildStatus, Info, RestrictionTypeLiteral, sort_restrictions
from squid.core.builds.domain.edit_policy import BuildEditDecision, decide_build_edit
from squid.core.builds.domain.models import SCHEMATIC_REQUIRED
from squid.core.builds.errors import BuildEditValidationError, BuildNotFoundError, BuildRevisionMismatchError
from squid.core.builds.form import SubmissionOrigin, build_edit_manifest
from squid.core.builds.history import BuildEditContext, HistoryOperation
from squid.core.builds.models import Build
from squid.core.conversations.domain import EntryKind, EventKind, NewEntry, Subject
from squid.core.conversations.reasons import ReasonChoice
from squid.core.errors import (
    AccountRequiredError,
    AuthorizationError,
    InvalidStateError,
    ValidationError,
)
from squid.core.permissions.application.services import PermissionService
from squid.core.permissions.domain.catalogue import (
    BUILD_SUBMISSION_APPROVE,
    BUILD_SUBMISSION_EDIT,
    BUILD_SUBMISSION_RECLASSIFY,
    BUILD_SUBMISSION_REJECT,
)
from squid.core.submissions.domain.build_edit import DraftFileEdit
from squid.core.unit_of_work import UnitOfWorkFactory
from squid.core.validation import FieldErrorCode, SimpleIssue, ValidationIssue
from squid.core.voting.domain import BuildEditVoteTarget

_edit_manifest = cache(build_edit_manifest)


def category_issues(build: Build) -> tuple[ValidationIssue, ...]:
    """What the form of a newly chosen category still needs from a build."""
    manifest = _edit_manifest()
    category = build.category.value
    fields = {field.id for field in manifest.fields_for(category)}
    # A reclassification can preserve facts the destination form does not ask for.
    answers = {key: value for key, value in BuildAnswers.of(build).answers.items() if key in fields}
    return manifest.answer_issues(category, answers, origin=SubmissionOrigin.DISCORD)


class BuildService:
    """Save new builds and apply edits to existing builds.

    Preparation resolves tags before locking. Saving rechecks the revision
    and permission in the write transaction.
    """

    def __init__(
        self,
        locks: BuildLockManager,
        restrictions: RestrictionReader,
        tags: BuildTagResolver,
        *,
        uow_factory: UnitOfWorkFactory[BuildUnitOfWork],
        permissions: PermissionService | None = None,
        actor: Actor,
    ) -> None:
        self._actor = actor
        self._uow_factory = uow_factory
        self._locks = locks
        self._restrictions = restrictions
        self._tags = tags
        self._permissions = permissions

    async def get(self, build_id: int) -> Build | None:
        async with self._uow_factory() as uow:
            build = await uow.builds.get(build_id)
            if build is None or not await visible_builds(
                (build,), self._actor, self._permissions, editing=True, uow=uow
            ):
                return None
            return build

    async def get_by_source_submission_draft_id(self, draft_id: UUID) -> Build | None:
        """Return the build previously finalized from a synchronized draft, if any."""
        async with self._uow_factory() as uow:
            build = await uow.builds.get_by_source_submission_draft_id(draft_id)
            if build is None or not await visible_builds(
                (build,), self._actor, self._permissions, editing=True, uow=uow
            ):
                return None
            return build

    async def next_attachment_review(self, after: int) -> int | None:
        async with self._uow_factory() as uow:
            if self._permissions is None:
                raise AuthorizationError
            await self._permissions.require(self._actor, BUILD_SUBMISSION_EDIT, uow=uow)
            return await uow.builds.next_attachment_review(after)

    async def list_ids_for_source_message(self, message_id: int) -> Sequence[int]:
        """Return IDs of builds linked to a Discord source message, in ascending order."""
        async with self._uow_factory() as uow:
            builds = await uow.builds.list_for_source_message(message_id)
            visible = await visible_builds(builds, self._actor, self._permissions, editing=True, uow=uow)
            return tuple(build.id for build in visible)

    async def save(
        self,
        build: Build,
        *,
        source: str,
        operation: HistoryOperation = "edit",
        correlation_kind: str | None = None,
        correlation_id: str | None = None,
    ) -> Build:
        """Prepare and persist a build.

        Workers use this operation to persist a complete aggregate.
        """
        actor = self._actor.require_worker()
        history = BuildEditContext.from_actor(
            actor, source=source, operation=operation, correlation_kind=correlation_kind, correlation_id=correlation_id
        )
        await self._prepare_for_persistence(build)
        # New builds have no ID to lock until their first flush.
        existing = build.id is not None  # pyright: ignore[reportUnnecessaryComparison]
        async with (
            self._locks.locked(build.id) if existing else nullcontext(),
            self._uow_factory() as uow,
            uow.builds.editing(
                actor=history.actor,
                source=history.source,
                operation=history.operation,
                correlation_kind=history.correlation_kind,
                correlation_id=history.correlation_id,
            ),
        ):
            if existing:
                current = await self._get_for_update(uow, build.id)
                self._check_revision(current, build.revision)
            await uow.builds.save(build)
            await uow.commit()
        return build

    async def clean_stale_locks(self) -> None:
        """Ask the lock manager to reclaim expired leases."""
        self._actor.require_worker()
        await self._locks.clean_stale()

    async def sort_restrictions(self, restrictions: Sequence[str]) -> dict[RestrictionTypeLiteral, list[str]]:
        """Group restriction names by bucket without writing them onto a build."""
        definitions = await self._restrictions.fetch_all_restrictions()
        return sort_restrictions(restrictions, {definition.name: definition.type for definition in definitions})

    async def prepare_for_account(
        self,
        build: Build,
        *,
        submitter_account_id: int,
        source_submission_draft_id: UUID,
        display_name: str | None,
        ai_generated: bool,
    ) -> Build:
        """Resolve submission metadata and derived values before the caller's transaction."""
        if not isinstance(self._actor, WorkerActor) and self._actor.require_account_id() != submitter_account_id:
            raise AuthorizationError
        build.submitter_account_id = submitter_account_id
        build.source_submission_draft_id = source_submission_draft_id
        build.display_name = display_name.strip() if display_name is not None and display_name.strip() else None
        build.ai_generated = ai_generated
        build.submission_status = BuildStatus.PENDING
        await self._prepare_for_persistence(build)
        return build

    async def apply_edit(
        self,
        build_id: int,
        spec: BuildSpec,
        *,
        extra_info: Info | None = None,
        reviewed_files: DraftFileEdit | None = None,
        expected_revision: int | None = None,
        source: str = "build_edit",
    ) -> Build:
        """Write `spec`, and `extra_info` if given, then recheck authority and revision before saving."""
        actor = self._actor
        if actor.linked_account_id is None:
            raise AccountRequiredError
        build = await self._get_required(build_id)
        self._check_revision(build, expected_revision)
        changes_extra_info = extra_info is not None and extra_info != build.extra_info
        if extra_info is not None:
            build.extra_info = extra_info
        await self.prepare_edit(build, replace(BuildState.of(build), spec=spec))
        async with (
            self._locks.locked(build_id),
            self._uow_factory() as uow,
            uow.builds.editing(actor=actor.linked_account_id, source=source, operation="edit"),
        ):
            current = await self._get_for_update(uow, build_id)
            self._check_revision(current, build.revision)
            fields = {name for name, _, _ in BuildState.of(current).changes_to(BuildState.of(build))}
            if reviewed_files is not None:
                assert self._permissions is not None
                await self._permissions.require(actor, BUILD_SUBMISSION_EDIT, uow=uow)
            if changes_extra_info:
                fields.add("extra_info")
            if await self.edit_decision(current, fields, uow=uow) is not BuildEditDecision.DIRECT:
                raise AuthorizationError
            await uow.builds.save(build)
            if reviewed_files is not None:
                await uow.builds.apply_files(build, reviewed_files, actor.linked_account_id)
            await uow.conversations.record_edit(build, actor.linked_account_id)
            await uow.commit()
        return build

    @staticmethod
    def _check_revision(build: Build, expected_revision: int | None) -> None:
        if expected_revision is not None and build.revision != expected_revision:
            assert build.id is not None
            raise BuildRevisionMismatchError(build.id, expected=expected_revision, current=build.revision)

    async def edit_decision(
        self, build: Build, fields: set[str], *, uow: BuildUnitOfWork | None = None
    ) -> BuildEditDecision:
        """Decide how the caller may change `fields` on `build`."""
        if self._permissions is None:
            msg = "Authorized editing requires a permission service."
            raise InvalidStateError(msg)
        is_moderator = (await self._permissions.check(self._actor, BUILD_SUBMISSION_EDIT, uow=uow)).allowed
        may_reclassify = (
            "category" in fields
            and (await self._permissions.check(self._actor, BUILD_SUBMISSION_RECLASSIFY, uow=uow)).allowed
        )
        return decide_build_edit(
            fields,
            status=build.submission_status,
            is_maintainer=build.is_maintainer(self._actor.linked_account_id),
            is_moderator=is_moderator,
            may_reclassify=may_reclassify,
        )

    async def authorize_edit(self, build: Build, *, uow: BuildUnitOfWork | None = None) -> None:
        """Require that the caller may directly apply extracted build facts."""
        if await self.edit_decision(build, {"recalculation"}, uow=uow) is not BuildEditDecision.DIRECT:
            raise AuthorizationError

    async def prepare_edit(self, build: Build, state: BuildState, *, suggestion: bool = False) -> Build:
        """Return `build` with `state` applied, without saving.

        The writer checks changed fields against the locked build. The result is `build` itself
        unless the state is for another category.
        """
        if (
            not (suggestion and build.submission_status is BuildStatus.APPROVED)
            and await self.edit_decision(build, set()) is BuildEditDecision.DENY
        ):
            raise AuthorizationError
        return await self._apply_state(build, state)

    @staticmethod
    async def require_schematic(uow: BuildUnitOfWork, build: Build, files: DraftFileEdit | None = None) -> None:
        """Reject an edit that leaves `build` without a schematic that its category requires."""
        if build.category not in SCHEMATIC_REQUIRED or (files is not None and files.schematics):
            return
        removed = () if files is None else files.selection.remove_schematics
        if not await uow.builds.has_schematic(build.id, without=removed):
            raise BuildEditValidationError((SimpleIssue(field="schematic", code=FieldErrorCode.REQUIRED),))

    @staticmethod
    async def write_edit(uow: BuildUnitOfWork, build: Build, author_account_id: int) -> None:
        """Save a prepared edit in the caller's history scope, first moving the build to its new category."""
        current = await uow.builds.get_for_update(build.id)
        if current is None:
            raise BuildNotFoundError(build.id)
        if current.category is not build.category:
            build.revision = await uow.builds.change_category(current, build)
        credits = build.credits
        await uow.builds.save(build)
        await uow.creators.file_credit_details(build.id, credits, account_id=author_account_id)

    async def apply_reviewed_edit(self, target: BuildEditVoteTarget, *, author_account_id: int, vote_id: int) -> bool:
        """Apply the exact reviewed change once, if its base revision still exists."""
        if self._actor.require_worker() != "events.core.vote_session.closed":
            raise AuthorizationError
        async with self._uow_factory() as uow:
            if not await self.write_reviewed_edit(uow, target, author_account_id=author_account_id, vote_id=vote_id):
                return False
            await uow.commit()
            return True

    async def write_reviewed_edit(
        self, uow: BuildUnitOfWork, target: BuildEditVoteTarget, *, author_account_id: int, vote_id: int
    ) -> bool:
        """Write an approved edit in `uow` without committing; the caller authorizes the approval.

        Returns False, writing nothing, when the build moved past the reviewed revision, the
        author may no longer propose it, or the change no longer applies exactly as voters saw it.
        """
        build = await uow.builds.get_for_update(target.build_id)
        if (
            build is None
            or build.revision != target.revision
            or not (
                build.is_maintainer(author_account_id)
                or (target.public_suggestion and build.submission_status is BuildStatus.APPROVED)
            )
        ):
            return False
        # Prepare on a detached copy, as direct edits do. Mutating the locked row
        # can flush new assignments before save binds their tag definitions, or
        # leave a rejected patch pending in the caller's transaction.
        build = await self.get(target.build_id)
        if build is None or build.revision != target.revision:
            return False
        before = BuildState.of(build)
        try:
            patch = dict(target.patch)
            document = patch.pop("draft_files", None)
            files = DRAFT_FILE_EDIT.validate_python(document) if document is not None else None
            build = await self._apply_state(build, before.edited(patch))
            await uow.builds.nominated_creators(build.credits)
        except ValidationError:
            return False
        changes = before.changes_to(BuildState.of(build))
        if files is not None:
            changes = (*changes, ("draft_files", None, document))
        if changes != target.changes:
            return False
        async with uow.builds.editing(
            actor=author_account_id,
            source="build_edit_vote",
            comment=target.comment,
            operation="moderation",
            correlation_kind="vote_session",
            correlation_id=str(vote_id),
        ):
            await self.write_edit(uow, build, author_account_id)
            if files is not None:
                await uow.builds.apply_files(build, files, author_account_id)
        return True

    async def approve(
        self,
        build_id: int,
        *,
        source: str,
        reviewed_revision: int | None = None,
        operation: HistoryOperation = "moderation",
        correlation_kind: str | None = None,
        correlation_id: str | None = None,
    ) -> Build:
        """Apply a vote approval under the build lease, ignoring builds already reviewed."""
        return await self._decide(
            build_id,
            BuildStatus.APPROVED,
            BuildEditContext.from_actor(
                self._history_actor(),
                source=source,
                operation=operation,
                correlation_kind=correlation_kind,
                correlation_id=correlation_id,
            ),
            reviewed_revision,
        )

    async def reject(
        self,
        build_id: int,
        *,
        source: str,
        reviewed_revision: int | None = None,
        operation: HistoryOperation = "moderation",
        correlation_kind: str | None = None,
        correlation_id: str | None = None,
        voter_reasons: Collection[str] = (),
    ) -> Build:
        """Apply a vote rejection under the build lease, ignoring builds already reviewed.

        The author sees *voter_reasons*, the reason codes voters gave, with the rejection.
        """
        return await self._decide(
            build_id,
            BuildStatus.REJECTED,
            BuildEditContext.from_actor(
                self._history_actor(),
                source=source,
                operation=operation,
                correlation_kind=correlation_kind,
                correlation_id=correlation_id,
            ),
            reviewed_revision,
            voter_reasons,
        )

    def _history_actor(self) -> int | str:
        principal = self._actor
        return principal.worker_name if isinstance(principal, WorkerActor) else principal.require_account_id()

    async def _decide(
        self,
        build_id: int,
        status: BuildStatus,
        history: BuildEditContext,
        reviewed_revision: int | None,
        voter_reasons: Collection[str] = (),
    ) -> Build:
        """Write a vote's decision and its event in the build's conversation.

        Only the vote outcome worker decides for the community, and the denial gives the
        `community_vote` reason, then the voters' own. Anyone else needs the decision's permission and gives none.
        """
        principal = self._actor
        approving = status is BuildStatus.APPROVED
        async with (
            self._locks.locked(build_id),
            self._uow_factory() as uow,
            uow.builds.editing(
                actor=history.actor,
                source=history.source,
                operation=history.operation,
                correlation_kind=history.correlation_kind,
                correlation_id=history.correlation_id,
            ),
        ):
            voted = isinstance(principal, WorkerActor)
            if voted:
                if principal.worker_name != "events.core.vote_session.closed":
                    raise AuthorizationError
            else:
                if self._permissions is None:
                    raise AuthorizationError
                node = BUILD_SUBMISSION_APPROVE if approving else BUILD_SUBMISSION_REJECT
                await self._permissions.require(self._actor, node, uow=uow)
            build = await self._get_for_update(uow, build_id)
            if reviewed_revision is not None and build.revision != reviewed_revision:
                return build
            if build.submission_status is not BuildStatus.PENDING:
                return build
            await (uow.builds.approve(build) if approving else uow.builds.reject(build))
            await uow.conversations.append(
                Subject(build_id),
                NewEntry(
                    kind=EntryKind.EVENT,
                    event=EventKind.APPROVED if approving else EventKind.REJECTED,
                    author_account_id=None if voted else principal.require_account_id(),
                    from_staff=True,
                    reasons=()
                    if approving or not voted
                    else tuple(ReasonChoice(code=code) for code in ("community_vote", *voter_reasons)),
                    revision=build.revision,
                ),
            )
            await uow.commit()
        return build

    async def _get_required(self, build_id: int) -> Build:
        build = await self.get(build_id)
        if build is None:
            raise BuildNotFoundError(build_id)
        return build

    @staticmethod
    async def _get_for_update(uow: BuildUnitOfWork, build_id: int) -> Build:
        build = await uow.builds.get_for_update(build_id)
        if build is None:
            raise BuildNotFoundError(build_id)
        return build

    async def stage(self, build: Build, state: BuildState) -> Build:
        """Apply a state to `build` as an edit does, resolving its tags, without checking or saving it.

        Return `build`, or a copy in the state's category when that differs.

        Previews stage an edit on a build they never save.
        """
        showcase_tags = BuildState.of(build).showcase_tags
        if (category := state.spec.category) is not None and category is not build.category:
            build = build.recategorized(category)
        if state.spec.version_spec is not None and state.spec.version_spec != build.version_spec:
            spec = state.spec.version_spec.normalized(build.release_catalogue)
            build.apply_spec(replace(state.spec, version_spec=spec))
        else:
            build.apply_spec(state.spec)
        build.record_eligible = state.record_eligible
        if state.new_community_tags:
            build.extra_info["new_community_tags"] = [tag.document() for tag in state.new_community_tags]
        else:
            build.extra_info.pop("new_community_tags", None)
        if state.verified:
            build.ai_generated = False
        if state.showcase_tags != showcase_tags:
            await replace_showcase_tags(build, state.showcase_tags, self._tags)
        await self._prepare_for_persistence(build)
        return build

    async def _apply_state(self, build: Build, state: BuildState) -> Build:
        """Write a state, including the showcase tags the model cannot resolve itself, and prepare derived values."""
        before = BuildAnswers.of(build).answers
        if state.spec.predecessor_id is not None and not (state.spec.iteration_note or "").strip():
            raise BuildEditValidationError((SimpleIssue(field="iteration_note", code=FieldErrorCode.REQUIRED),))
        if state.spec.predecessor_id not in {None, build.predecessor_id}:
            await self._require_earlier_version(build, state.spec.predecessor_id)
        category = build.category
        build = await self.stage(build, state)
        problems = (
            _edit_manifest().transition_issues(
                category.value, before, BuildAnswers.of(build).answers, origin=SubmissionOrigin.DISCORD
            )
            if build.category is category
            else category_issues(build)
        )
        if problems:
            raise BuildEditValidationError(problems)
        return build

    async def _require_earlier_version(self, build: Build, predecessor_id: int | None) -> None:
        """Require a published build that is not `build` or one of its own later versions."""
        problem = SimpleIssue(field="earlier_version", code=FieldErrorCode.INVALID_VALUE)
        async with self._uow_factory() as uow:
            earlier = await uow.builds.get(predecessor_id) if predecessor_id is not None else None
            if earlier is None or earlier.submission_status is not BuildStatus.APPROVED:
                raise BuildEditValidationError((problem,))
            seen: set[int] = set()
            while earlier is not None and earlier.id not in seen:
                if earlier.id == build.id:
                    raise BuildEditValidationError((problem,))
                seen.add(earlier.id)
                earlier = await uow.builds.get(earlier.predecessor_id) if earlier.predecessor_id is not None else None

    async def _prepare_for_persistence(self, build: Build) -> None:
        """Resolve application-owned defaults and derived values before a relational write."""
        # Resolve the editable tag names into tag assignments here, at the
        # last application-owned step, so the repository persists build.tags
        # verbatim and unresolvable names are recorded before anything is saved.
        await apply_build_tags(build, self._tags)
