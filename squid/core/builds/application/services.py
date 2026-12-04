"""Application services for build submission and editing."""

from collections.abc import Sequence
from functools import cache
from uuid import UUID

from whenever import Instant

from squid.core.actors import ActingContext, Actor, WorkerActor, application_operation
from squid.core.builds.application.edit_values import build_values, changed_build_values
from squid.core.builds.application.editing import BuildEditPatch
from squid.core.builds.application.ports import (
    BuildLockManager,
    BuildUnitOfWork,
    DefaultVersionResolver,
)
from squid.core.builds.application.queries import visible_builds
from squid.core.builds.application.restrictions import RestrictionReader
from squid.core.builds.application.tags import BuildTagResolver, apply_build_tags, replace_showcase_tags
from squid.core.builds.domain import BuildInput, BuildStatus, RestrictionTypeLiteral, sort_restrictions
from squid.core.builds.domain.compatibility import BuildEditions, PendingVersionResults
from squid.core.builds.domain.edit_policy import BuildEditDecision, decide_build_edit
from squid.core.builds.errors import BuildEditValidationError, BuildNotFoundError, BuildRevisionMismatchError
from squid.core.builds.history import BuildEditContext, HistoryOperation
from squid.core.builds.models import Build
from squid.core.errors import (
    AccountRequiredError,
    AuthorizationError,
    InvalidStateError,
    NotFoundError,
    ValidationError,
)
from squid.core.permissions.application.services import PermissionService
from squid.core.permissions.domain.catalogue import (
    BUILD_SUBMISSION_APPROVE,
    BUILD_SUBMISSION_EDIT,
    BUILD_SUBMISSION_REJECT,
    REPORT_SUBMIT,
)
from squid.core.sentinel import UNSET
from squid.core.submissions.application.build_answers import answers_from_build
from squid.core.submissions.application.forms import build_edit_manifest
from squid.core.submissions.domain import SubmissionOrigin
from squid.core.unit_of_work import UnitOfWorkFactory
from squid.core.voting.domain import BuildEditVoteTarget
from squid.core.worker_context import worker_scope

_edit_manifest = cache(build_edit_manifest)


class BuildService:
    """Save new builds and apply edits to existing builds.

    Preparation resolves tags before locking. Saving rechecks the revision
    and permission in the write transaction.
    """

    def __init__(
        self,
        locks: BuildLockManager,
        restrictions: RestrictionReader,
        versions: DefaultVersionResolver,
        tags: BuildTagResolver,
        *,
        uow_factory: UnitOfWorkFactory[BuildUnitOfWork],
        permissions: PermissionService | None = None,
    ) -> None:
        self._uow_factory = uow_factory
        self._locks = locks
        self._restrictions = restrictions
        self._versions = versions
        self._tags = tags
        self._permissions = permissions

    @application_operation
    async def get(self, build_id: int, *, context: ActingContext) -> Build | None:
        async with self._uow_factory() as uow:
            build = await uow.builds.get_by_id(build_id)
            if build is None or not await visible_builds((build,), context, self._permissions, editing=True, uow=uow):
                return None
            return build

    @application_operation
    async def get_by_source_submission_draft_id(self, draft_id: UUID, *, context: ActingContext) -> Build | None:
        """Return the build previously finalized from a synchronized draft, if any."""
        async with self._uow_factory() as uow:
            build = await uow.builds.get_by_source_submission_draft_id(draft_id)
            if build is None or not await visible_builds((build,), context, self._permissions, editing=True, uow=uow):
                return None
            return build

    @application_operation
    async def next_attachment_review(self, after: int, *, context: ActingContext) -> int | None:
        async with self._uow_factory() as uow:
            if self._permissions is None:
                raise AuthorizationError
            await self._permissions.require(context.effective, BUILD_SUBMISSION_EDIT, uow=uow)
            return await uow.builds.next_attachment_review(after)

    @application_operation
    async def list_ids_for_source_message(self, message_id: int, *, context: ActingContext) -> Sequence[int]:
        """Return IDs of builds linked to a Discord source message, in ascending order."""
        async with self._uow_factory() as uow:
            ids = await uow.builds.list_ids_for_source_message(message_id)
            if not ids:
                return ()
            builds = await uow.builds.get_many(ids)
            visible = await visible_builds(builds, context, self._permissions, editing=True, uow=uow)
            return tuple(build.id for build in visible)

    @application_operation
    async def save(
        self,
        build: Build,
        *,
        source: str,
        operation: HistoryOperation = "edit",
        correlation_kind: str | None = None,
        correlation_id: str | None = None,
        context: ActingContext,
    ) -> Build:
        """Prepare and persist a build.

        Workers use this operation to persist a complete aggregate.
        """
        actor = context.require_worker()
        history = BuildEditContext.from_actor(
            actor, source=source, operation=operation, correlation_kind=correlation_kind, correlation_id=correlation_id
        )
        await self._persist(build, context=history)
        return build

    async def clean_stale_locks(self, *, context: ActingContext, older_than: Instant) -> None:
        """Ask the lock manager to reclaim expired leases."""
        with worker_scope(context):
            await self._locks.clean_stale(older_than=older_than)

    @application_operation
    async def classify_restrictions[BuildT: (Build, BuildInput)](
        self, build: BuildT, restrictions: Sequence[str], *, context: ActingContext
    ) -> BuildT:
        """Replace a build's restrictions using repository-owned metadata."""
        definitions = await self._restrictions.fetch_all_restrictions()
        build.classify_restrictions(restrictions, {definition.name: definition.type for definition in definitions})
        return build

    @application_operation
    async def sort_restrictions(
        self, restrictions: Sequence[str], *, context: ActingContext
    ) -> dict[RestrictionTypeLiteral, list[str]]:
        """Group restriction names by bucket without writing them onto a build."""
        definitions = await self._restrictions.fetch_all_restrictions()
        return sort_restrictions(restrictions, {definition.name: definition.type for definition in definitions})

    @application_operation
    async def prepare_for_account(
        self,
        build: Build,
        *,
        submitter_account_id: int,
        source_submission_draft_id: UUID,
        display_name: str | None,
        ai_generated: bool,
        context: ActingContext,
    ) -> Build:
        """Resolve submission metadata and derived values before the caller's transaction."""
        if (
            not isinstance(context.effective, WorkerActor)
            and context.effective.require_account_id() != submitter_account_id
        ):
            raise AuthorizationError
        build.submitter_account_id = submitter_account_id
        build.source_submission_draft_id = source_submission_draft_id
        build.display_name = display_name.strip() if display_name is not None and display_name.strip() else None
        build.ai_generated = ai_generated
        build.submission_status = BuildStatus.PENDING
        await self._prepare_for_persistence(build)
        return build

    @application_operation
    async def report_compatibility(
        self, build_id: int, version: str, *, compatible: bool, context: ActingContext
    ) -> bool:
        """Record that a build works or fails on a release, and return whether the result counts yet.

        Results from the build's maintainers and from moderators count at once. Other members may
        report on approved builds; their result waits until one of those confirms it, and reporting
        again replaces their waiting result. A release without an edition, such as "1.21.4", is
        read in the build's edition, or Java when the build names none or both.
        """
        actor = context.effective
        account_id = actor.require_account_id()
        if self._permissions is None:
            raise AuthorizationError
        async with self._uow_factory() as uow:
            await self._permissions.require(actor, REPORT_SUBMIT, uow=uow)
            build = await uow.builds.get_for_update(build_id)
            if build is None:
                raise BuildNotFoundError(build_id)
            confirmed = await self._settles_results(build, actor, uow)
            if not confirmed and build.submission_status is not BuildStatus.APPROVED:
                raise BuildNotFoundError(build_id)
            await uow.builds.report_compatibility(
                build_id,
                _release_name(build, version),
                compatible=compatible,
                account_id=account_id,
                confirmed=confirmed,
            )
            await uow.commit()
            return confirmed

    @application_operation
    async def pending_version_results(self, build_id: int, *, context: ActingContext) -> list[PendingVersionResults]:
        """Unconfirmed results on a build anyone can see. They do not change the build's releases."""
        async with self._uow_factory() as uow:
            build = await uow.builds.get_by_id(build_id)
            if build is None or not await visible_builds((build,), context, self._permissions, uow=uow):
                raise BuildNotFoundError(build_id)
            return await uow.builds.pending_version_results(build_id)

    @application_operation
    async def may_settle_version_results(self, build_id: int, *, context: ActingContext) -> bool:
        """Whether the caller maintains or moderates the build, so may confirm members' results."""
        async with self._uow_factory() as uow:
            build = await uow.builds.get_by_id(build_id)
            return build is not None and await self._settles_results(build, context.effective, uow)

    @application_operation
    async def pending_version_result_page(
        self, offset: int, limit: int, *, context: ActingContext
    ) -> list[PendingVersionResults]:
        """Unconfirmed results on every build, grouped by build and release, oldest first."""
        if self._permissions is None:
            raise AuthorizationError
        await self._permissions.require(context.effective, BUILD_SUBMISSION_EDIT)
        async with self._uow_factory() as uow:
            return await uow.builds.pending_version_results(None, offset, limit)

    @application_operation
    async def settle_version_results(
        self, build_id: int, version: str, *, compatible: bool | None, context: ActingContext
    ) -> list[int | None]:
        """Confirm the waiting results on a release that agree with `compatible`, and reject the rest.

        None rejects them all. Only the build's maintainers and moderators may settle results.
        Returns the reporters whose results were settled.

        Raises:
            NotFoundError: No results were waiting on that release.
        """
        actor = context.effective
        reviewer_id = actor.require_account_id()
        async with self._uow_factory() as uow:
            build = await uow.builds.get_for_update(build_id)
            if build is None:
                raise BuildNotFoundError(build_id)
            if not await self._settles_results(build, actor, uow):
                raise AuthorizationError
            reporters = await uow.builds.settle_version_results(
                build_id, _release_name(build, version), compatible=compatible, reviewer_id=reviewer_id
            )
            if not reporters:
                raise NotFoundError
            await uow.commit()
            return reporters

    async def _settles_results(self, build: Build, actor: Actor, uow: BuildUnitOfWork) -> bool:
        if build.is_maintainer(actor.linked_account_id):
            return True
        return (
            self._permissions is not None
            and (await self._permissions.check(actor, BUILD_SUBMISSION_EDIT, uow=uow)).allowed
        )

    @application_operation
    async def edit(
        self,
        build_id: int,
        patch: BuildEditPatch,
        *,
        source: str,
        operation: HistoryOperation = "edit",
        correlation_kind: str | None = None,
        correlation_id: str | None = None,
        expected_revision: int | None = None,
        context: ActingContext,
    ) -> Build:
        """Apply a trusted caller's patch using a short, revision-checked write."""
        actor = context.require_worker()
        history = BuildEditContext.from_actor(
            actor, source=source, operation=operation, correlation_kind=correlation_kind, correlation_id=correlation_id
        )
        build = await self._prepare_edit(build_id, patch, expected_revision=expected_revision)
        await self._persist_prepared(build, context=history)
        return build

    @application_operation
    async def apply_edit(
        self,
        build_id: int,
        patch: BuildEditPatch,
        *,
        expected_revision: int | None = None,
        source: str = "build_edit",
        context: ActingContext,
    ) -> Build:
        """Prepare an edit, then recheck current authority and revision before writing."""
        actor = context.effective
        if actor.linked_account_id is None:
            raise AccountRequiredError
        build = await self._get_required(build_id)
        self._check_revision(build, expected_revision)
        changes_extra_info = patch.extra_info is not UNSET and patch.extra_info != build.extra_info
        await self.prepare_edit(build, patch, context=context)
        await self._persist_prepared(
            build,
            actor=actor,
            changes_extra_info=changes_extra_info,
            context=BuildEditContext(operation="edit", source=source, actor_account_id=actor.linked_account_id),
        )
        return build

    async def _prepare_edit(self, build_id: int, patch: BuildEditPatch, *, expected_revision: int | None) -> Build:
        build = await self._get_required(build_id)
        self._check_revision(build, expected_revision)
        await self._apply_patch(build, patch)
        return build

    @staticmethod
    def _check_revision(build: Build, expected_revision: int | None) -> None:
        if expected_revision is not None and build.revision != expected_revision:
            assert build.id is not None
            raise BuildRevisionMismatchError(build.id, expected=expected_revision, current=build.revision)

    @application_operation
    async def edit_decision(
        self,
        build: Build,
        fields: set[str],
        *,
        uow: BuildUnitOfWork | None = None,
        context: ActingContext,
    ) -> BuildEditDecision:
        actor = context.effective
        if self._permissions is None:
            msg = "Authorized editing requires a permission service."
            raise InvalidStateError(msg)
        is_moderator = (await self._permissions.check(actor, BUILD_SUBMISSION_EDIT, uow=uow)).allowed
        return decide_build_edit(
            fields,
            status=build.submission_status,
            is_maintainer=build.is_maintainer(actor.linked_account_id),
            is_moderator=is_moderator,
        )

    @application_operation
    async def authorize_edit(self, build: Build, *, uow: BuildUnitOfWork | None = None, context: ActingContext) -> None:
        """Require direct authority for workflows that apply extracted build facts."""
        if await self.edit_decision(build, {"recalculation"}, uow=uow, context=context) is not BuildEditDecision.DIRECT:
            raise AuthorizationError

    @application_operation
    async def prepare_edit(
        self, build: Build, patch: BuildEditPatch, *, suggestion: bool = False, context: ActingContext
    ) -> Build:
        """Apply a candidate patch. The writer checks changed fields against the locked build."""
        if (
            not (suggestion and build.submission_status is BuildStatus.APPROVED)
            and await self.edit_decision(build, set(), context=context) is BuildEditDecision.DENY
        ):
            raise AuthorizationError
        await self._apply_patch(build, patch)
        return build

    @application_operation
    async def apply_reviewed_edit(
        self, target: BuildEditVoteTarget, *, author_account_id: int, vote_id: int, context: ActingContext
    ) -> bool:
        """Apply the exact reviewed change once, if its base revision still exists."""
        if context.require_worker() != "events.core.vote_session.closed":
            raise AuthorizationError
        async with self._uow_factory() as uow:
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
            before = build_values(build)
            try:
                await self._apply_patch(build, BuildEditPatch.from_attributes(target.patch))
            except ValidationError:
                return False
            if changed_build_values(before, build_values(build)) != target.changes:
                return False
            async with uow.builds.editing(
                actor=author_account_id,
                source="build_edit_vote",
                operation="moderation",
                correlation_kind="vote_session",
                correlation_id=str(vote_id),
            ):
                await uow.builds.save(build)
            await uow.commit()
            return True

    @application_operation
    async def approve(
        self,
        build_id: int,
        *,
        source: str,
        reviewed_revision: int | None = None,
        operation: HistoryOperation = "moderation",
        correlation_kind: str | None = None,
        correlation_id: str | None = None,
        context: ActingContext,
    ) -> Build:
        """Apply a vote approval under the build lease, ignoring builds already reviewed."""
        principal = context.effective
        actor = principal.worker_name if isinstance(principal, WorkerActor) else principal.require_account_id()
        history = BuildEditContext.from_actor(
            actor, source=source, operation=operation, correlation_kind=correlation_kind, correlation_id=correlation_id
        )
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
            if isinstance(principal, WorkerActor):
                if principal.worker_name != "events.core.vote_session.closed":
                    raise AuthorizationError
            else:
                if self._permissions is None:
                    raise AuthorizationError
                await self._permissions.require(context.effective, BUILD_SUBMISSION_APPROVE, uow=uow)
            build = await self._get_for_update(uow, build_id)
            if reviewed_revision is not None and build.revision != reviewed_revision:
                return build
            if build.submission_status is not BuildStatus.PENDING:
                return build
            await uow.builds.approve(build)
            await uow.commit()
        return build

    @application_operation
    async def reject(
        self,
        build_id: int,
        *,
        source: str,
        reviewed_revision: int | None = None,
        operation: HistoryOperation = "moderation",
        correlation_kind: str | None = None,
        correlation_id: str | None = None,
        context: ActingContext,
    ) -> Build:
        """Apply a vote rejection under the build lease, ignoring builds already reviewed."""
        principal = context.effective
        actor = principal.worker_name if isinstance(principal, WorkerActor) else principal.require_account_id()
        history = BuildEditContext.from_actor(
            actor, source=source, operation=operation, correlation_kind=correlation_kind, correlation_id=correlation_id
        )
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
            if isinstance(principal, WorkerActor):
                if principal.worker_name != "events.core.vote_session.closed":
                    raise AuthorizationError
            else:
                if self._permissions is None:
                    raise AuthorizationError
                await self._permissions.require(context.effective, BUILD_SUBMISSION_REJECT, uow=uow)
            build = await self._get_for_update(uow, build_id)
            if reviewed_revision is not None and build.revision != reviewed_revision:
                return build
            if build.submission_status is not BuildStatus.PENDING:
                return build
            await uow.builds.reject(build)
            await uow.commit()
        return build

    async def _get_required(self, build_id: int) -> Build:
        build = await self.get(build_id, context=ActingContext.current())
        if build is None:
            raise BuildNotFoundError(build_id)
        return build

    @staticmethod
    async def _get_for_update(uow: BuildUnitOfWork, build_id: int) -> Build:
        build = await uow.builds.get_for_update(build_id)
        if build is None:
            raise BuildNotFoundError(build_id)
        return build

    async def _persist(self, build: Build, *, context: BuildEditContext) -> None:
        await self._prepare_for_persistence(build)
        await self._persist_prepared(build, context=context)

    async def _persist_prepared(
        self, build: Build, *, context: BuildEditContext, actor: Actor | None = None, changes_extra_info: bool = False
    ) -> None:
        """Save prepared values within a short write scope.

        For existing builds, the application lease covers this scope, and
        get_for_update holds a database row lock until commit.
        """
        # ORM identity columns may still be None before flush.
        if build.id is None:  # pyright: ignore[reportUnnecessaryComparison]
            async with (
                self._uow_factory() as uow,
                uow.builds.editing(
                    actor=context.actor,
                    source=context.source,
                    operation=context.operation,
                    correlation_kind=context.correlation_kind,
                    correlation_id=context.correlation_id,
                ),
            ):
                await uow.builds.save(build)
                await uow.commit()
        else:
            async with (
                self._locks.locked(build.id),
                self._uow_factory() as uow,
                uow.builds.editing(
                    actor=context.actor,
                    source=context.source,
                    operation=context.operation,
                    correlation_kind=context.correlation_kind,
                    correlation_id=context.correlation_id,
                ),
            ):
                current = await self._get_for_update(uow, build.id)
                self._check_revision(current, build.revision)
                if actor is not None:
                    fields = {name for name, _, _ in changed_build_values(build_values(current), build_values(build))}
                    if current.ai_generated != build.ai_generated:
                        fields.add("ai_generated")
                    if changes_extra_info:
                        fields.add("extra_info")
                    if (
                        await self.edit_decision(current, fields, uow=uow, context=ActingContext.for_actor(actor))
                        is not BuildEditDecision.DIRECT
                    ):
                        raise AuthorizationError
                await uow.builds.save(build)
                await uow.commit()

    async def _apply_patch(self, build: Build, patch: BuildEditPatch) -> None:
        """Apply a patch, including the showcase tags it cannot resolve itself, and prepare derived values."""
        before = answers_from_build(build).answers
        patch.apply(build)
        if patch.showcase_tags is not UNSET:
            await replace_showcase_tags(build, patch.showcase_tags, self._tags, context=ActingContext.current())
        await self._prepare_for_persistence(build)
        problems = _edit_manifest().transition_issues(
            build.category.value.lower(), before, answers_from_build(build).answers, origin=SubmissionOrigin.DISCORD
        )
        if problems:
            raise BuildEditValidationError(problems)

    async def _prepare_for_persistence(self, build: Build) -> None:
        """Resolve application-owned defaults and derived values before a relational write."""
        # Resolve the editable tag names into tag assignments here, at the
        # last application-owned step, so the repository persists build.tags
        # verbatim and unresolvable names are recorded before anything is saved.
        await apply_build_tags(build, self._tags, context=ActingContext.current())


def _release_name(build: Build, version: str) -> str:
    version = version.strip()
    if version.split(" ", 1)[0].casefold() in {"java", "bedrock"}:
        return version
    editions = BuildEditions.from_compatibility(build.version_spec, build.versions)
    edition = next(iter(editions)) if len(editions) == 1 else "Java"
    return f"{edition} {version}"
