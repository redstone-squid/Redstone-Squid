"""Create and finalize revision-guarded drafts against an approved build, or one in review."""

from collections.abc import Mapping, Set
from dataclasses import replace
from typing import Protocol, override
from uuid import UUID

from whenever import Instant

from squid.core.actors import Actor
from squid.core.builds.application.edit_answers import BuildAnswers
from squid.core.builds.application.edit_values import BuildState
from squid.core.builds.application.edits import BUILD_EDIT, BuildFieldsEdit, BuildFieldsUnitOfWork
from squid.core.builds.application.services import BuildService
from squid.core.builds.domain import BuildStatus, UnresolvedTags
from squid.core.builds.domain.credits import Credit, CreditedName, NoOne
from squid.core.builds.domain.edit_policy import BuildEditDecision
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.errors import BuildNotFoundError, BuildRevisionMismatchError
from squid.core.builds.form import SubmissionOrigin
from squid.core.builds.form.manifest import LOCATION_FIELDS
from squid.core.builds.models import Build
from squid.core.edits.domain import (
    EditCommand,
    EditTarget,
    EditValues,
    Revision,
    RevisionConflictError,
    require_revision,
)
from squid.core.errors import AuthorizationError, JSONValue, ValidationError
from squid.core.messages.domain import MessageSnapshot
from squid.core.permissions.application import PermissionService
from squid.core.permissions.domain.catalogue import BUILD_SUBMISSION_CREATE, BUILD_SUBMISSION_EDIT
from squid.core.submissions.application.build_target import ApprovedSubmissionTags, preview_build
from squid.core.submissions.application.drafts import (
    DraftRepository,
    DraftUnitOfWork,
    StoredDraft,
    SubmissionDraftService,
)
from squid.core.submissions.application.forms import SubmissionFormService
from squid.core.submissions.application.prefill import prefill_submission
from squid.core.submissions.domain import DraftRevisionConflictError, DraftStatus
from squid.core.submissions.domain.build_edit import DraftEditResult, DraftEditSource, DraftFileEdit, EditFileSelection
from squid.core.submissions.errors import DraftCategoryFixedError, DraftStateConflictError
from squid.core.tags.domain import TagModerationStatus
from squid.core.unit_of_work import UnitOfWorkFactory


class EditDraftRepository(DraftRepository, Protocol):
    async def active_edit(self, account_id: int, build_id: int) -> StoredDraft | None:
        """The account's newest unexpired, unsubmitted edit draft of the build."""

    @override
    async def change_category(
        self,
        draft_id: UUID,
        category: str,
        answers: Mapping[str, JSONValue],
        *,
        source_issues: tuple[str, ...],
        base_revision: int,
        updated_at: Instant,
        expires_at: Instant | None,
        edit_source: DraftEditSource | None = None,
    ) -> StoredDraft:
        """Move a draft as `DraftRepository` does, replacing the source answers of an edit draft."""
        ...

    async def source_confirmed(self, build_id: int, revision: int) -> bool: ...

    async def confirm_source(self, build_id: int, revision: int, account_id: int) -> None: ...

    async def file_edit(
        self, draft_id: UUID, build_id: int, selection: EditFileSelection, *, author_account_id: int
    ) -> DraftFileEdit | None: ...

    async def lock_edit(self, draft_id: UUID) -> StoredDraft: ...

    async def rebase_edit(
        self,
        draft_id: UUID,
        account_id: int,
        *,
        expected_revision: int,
        source: DraftEditSource,
        answers: Mapping[str, JSONValue],
        now: Instant,
    ) -> StoredDraft: ...

    async def source_snapshots(self, build_id: int) -> tuple[MessageSnapshot, ...]:
        """The stored Discord messages a build came from, in order."""
        ...

    async def finish_edit(self, draft_id: UUID, result: DraftEditResult, now: Instant) -> None: ...


class BuildDraftUnitOfWork(BuildFieldsUnitOfWork, DraftUnitOfWork, Protocol):
    @property
    @override
    def submission_drafts(self) -> EditDraftRepository: ...


class BuildDraftEditor:
    def __init__(
        self,
        drafts: SubmissionDraftService,
        builds: BuildService,
        forms: SubmissionFormService,
        permissions: PermissionService,
        factory: UnitOfWorkFactory[BuildDraftUnitOfWork],
        *,
        tags: ApprovedSubmissionTags,
        actor: Actor,
    ) -> None:
        self._actor = actor
        self._tags = tags
        self.drafts = drafts
        self.builds = builds
        self.forms = forms
        self.permissions = permissions
        self.factory = factory
        self.handler = BuildFieldsEdit(builds, suggestions=True)

    @staticmethod
    def public_answers(build: Build, *, hidden: Set[str]) -> BuildAnswers:
        """The answers an edit draft starts from, without the `hidden` ones.

        Credits leave out who they identify. An edit draft can change only the fields its answers hold.
        """
        saved = BuildAnswers.of(build)
        if "credits" in saved.answers:
            saved.answers["credits"] = [credit.public().to_json() for credit in build.spec().credits]
        for key in hidden:
            saved.answers.pop(key, None)
        return saved

    async def source_confirmed(self, build_id: int, revision: int) -> bool:
        async with self.factory() as uow:
            return await uow.submission_drafts.source_confirmed(build_id, revision)

    async def confirm_source(self, build_id: int, revision: int) -> None:
        """Only a credited creator of the variation can attest to its source."""
        account_id = self._actor.require_account_id()
        async with self.factory() as uow:
            build = await uow.builds.get_for_update(build_id)
            if build is None or build.submission_status is not BuildStatus.APPROVED:
                raise BuildNotFoundError(build_id)
            if account_id not in build.credited_creator_account_ids:
                raise AuthorizationError
            if build.revision != revision:
                raise BuildRevisionMismatchError(build_id, expected=revision, current=build.revision)
            earlier = await uow.builds.get(build.predecessor_id) if build.predecessor_id else None
            if earlier is None or earlier.submission_status is not BuildStatus.APPROVED:
                message = "Only a published source can be confirmed."
                raise ValidationError(message)
            await uow.submission_drafts.confirm_source(build_id, revision, account_id)
            await uow.commit()

    async def open(self, build_id: int, capabilities: frozenset[str], locale: str | None) -> tuple[StoredDraft, bool]:
        """Return the caller's edit draft of a build and whether it is saved.

        Without a saved one, return an unsaved draft with the build's answers. Opening the
        editor saves nothing: `create` with that draft's ID saves it on the first change.
        """
        build = await self._load_editable(build_id)
        async with self.factory() as uow:
            saved = await uow.submission_drafts.active_edit(self._actor.require_account_id(), build_id)
        if saved is not None:
            return saved, True
        return await self._compose_edit(build, capabilities, locale), False

    async def create(
        self,
        build_id: int,
        category: str,
        capabilities: frozenset[str],
        locale: str | None,
        *,
        iteration_note: str | None = None,
        split_revision: int | None = None,
        draft_id: UUID | None = None,
        origin: SubmissionOrigin = SubmissionOrigin.WEB,
    ) -> StoredDraft:
        """Start an edit, a linked variation, or an independent draft split from a published revision."""
        build = await self._load_editable(build_id)
        if build.category.value != category:
            message = "Draft category must match the source build."
            raise ValidationError(message)
        if iteration_note is None and split_revision is None:
            return await self.drafts.create(await self._compose_edit(build, capabilities, locale, draft_id))
        if build.submission_status is not BuildStatus.APPROVED:
            raise BuildNotFoundError(build_id)
        if split_revision is not None:
            await self.permissions.require(self._actor, BUILD_SUBMISSION_EDIT)
            if iteration_note is not None:
                raise ValidationError
            if build.revision != split_revision:
                raise BuildRevisionMismatchError(build_id, expected=split_revision, current=build.revision)
        note = iteration_note.strip() if iteration_note is not None else None
        if note is not None and (not note or len(note) > 500):
            message = "Describe what changed in 1 to 500 characters."
            raise ValidationError(message)
        source = replace(
            build.spec(),
            credits=tuple(
                Credit(
                    who=c.who if isinstance(c.who, NoOne) else CreditedName(c.name),
                    role=c.role,
                    display_role=c.display_role,
                )
                for c in build.credits
            ),
            completion_time=None,
            completion_evidence=None,
            predecessor_id=None,
            links=(),
            server_address=None,
            server_coordinates=None,
            server_command=None,
        )
        if (door := source.door) is not None and door.parameterization is not None:
            source = replace(source, details=replace(door, parameterization=door.parameterization.for_variation()))
        prefill = await prefill_submission(source, self.forms, origin=origin)
        messages: tuple[MessageSnapshot, ...] = ()
        if split_revision is not None:
            async with self.factory() as uow:
                messages = await uow.submission_drafts.source_snapshots(build_id)
        composed = await self.drafts.compose(
            owner_account_id=self._actor.require_account_id(),
            category=category,
            origin=origin,
            client_capabilities=capabilities,
            locale=locale,
            predecessor_id=build.id if note else None,
            iteration_note=note,
            initial_answers=prefill.answers,
            source_messages=messages,
            draft_id=draft_id,
        )
        return await self.drafts.create(composed)

    async def preview(self, draft_id: UUID, locale: str | None) -> Build:
        """Return the build a draft would make, or for an edit draft, its build with the draft's changes.

        Nothing is saved, and a new build has ID 0. The draft's own uploads are not attached;
        for an edit, the build keeps its published media and schematics.
        """
        draft = await self.drafts.get_accessible(draft_id)
        source = draft.edit_source
        if source is None:
            definitions = {
                definition.stable_key: definition
                for definition in await self._tags.public_definitions()
                if definition.moderation_status is TagModerationStatus.APPROVED
            }
            versions = await self.forms.options("approved_source_versions", draft.snapshot.category, locale=None)
            build = preview_build(
                draft.snapshot.category,
                draft.snapshot.answers,
                definitions,
                versions.releases,
                ai_generated=draft.ingested,
            )
            build.id = 0  # A new build's page needs an ID, and no build has this one.
            return build
        build = await self.builds.get(source.build_id)
        if build is None:
            raise BuildNotFoundError(source.build_id)
        unresolved = build.unresolved
        state = BuildState.of(build)
        declared = build.compatibility
        build = await self.builds.stage(build, await self._edited(draft, state, unresolved, locale))
        if build.compatibility != declared:
            build.project_releases()
        return build

    async def _edited(
        self, draft: StoredDraft, state: BuildState, unresolved: UnresolvedTags, locale: str | None
    ) -> BuildState:
        """Return `state` in an edit draft's category, edited by its answers."""
        source = draft.edit_source
        assert source is not None
        state = state.recategorized(BuildKind(draft.snapshot.category))
        answers = draft.snapshot.answers
        # Editing an unofficial name also rebuilds the corresponding list of approved names.
        options = {
            catalogue: (await self.forms.options(catalogue, draft.snapshot.category, locale=locale)).options
            for fields, catalogue in (
                (("restrictions", "restriction_proposals", "door_form"), "approved_restrictions"),
                (("patterns", "pattern_proposals"), "approved_patterns"),
            )
            if any(answers.get(key) != source.answers.get(key) for key in fields)
        }
        # Compare against the answers the editor actually saw. A reload can reorder tags.
        return BuildAnswers(source.answers, unresolved).edited(state, answers, options)

    async def _load_editable(self, build_id: int) -> Build:
        await self.permissions.require(self._actor, BUILD_SUBMISSION_CREATE)
        return await self._require_editable(build_id, await self.builds.get(build_id))

    async def _require_editable(
        self, build_id: int, build: Build | None, *, uow: BuildDraftUnitOfWork | None = None
    ) -> Build:
        """Return an approved build, or a pending one if the caller may edit it directly.

        Nobody can propose changes to a pending build, so others are told it does not exist.
        """
        if build is not None:
            if build.submission_status is BuildStatus.APPROVED:
                return build
            if (
                build.submission_status is BuildStatus.PENDING
                and await self.builds.edit_decision(build, set(), uow=uow) is BuildEditDecision.DIRECT
            ):
                return build
        raise BuildNotFoundError(build_id)

    @staticmethod
    async def _submission_of(uow: BuildDraftUnitOfWork, build: Build) -> UUID | None:
        """The submission a pending build is reviewed in."""
        if build.submission_status is not BuildStatus.PENDING:
            return None
        case = await uow.conversations.build_case(build.id)
        return None if case is None else case.submission_id

    async def _compose_edit(
        self, build: Build, capabilities: frozenset[str], locale: str | None, draft_id: UUID | None = None
    ) -> StoredDraft:
        hidden: set[str] = set()
        if await self.builds.edit_decision(build, {"server_address"}) is BuildEditDecision.DENY:
            hidden |= LOCATION_FIELDS
        if (
            build.submission_status is BuildStatus.PENDING
            and await self.builds.edit_decision(build, {"credits"}) is BuildEditDecision.DENY
        ):
            hidden.add("credits")
        answers = self.public_answers(build, hidden=hidden).answers
        async with self.factory() as uow:
            submission_id = await self._submission_of(uow, build)
        return await self.drafts.compose(
            owner_account_id=self._actor.require_account_id(),
            category=build.category.value,
            origin=SubmissionOrigin.WEB,
            client_capabilities=capabilities,
            locale=locale,
            edit_source=DraftEditSource(
                build_id=build.id, revision=build.revision, answers=answers, submission_id=submission_id
            ),
            draft_id=draft_id,
        )

    async def rebase(self, draft_id: UUID, expected_revision: int) -> StoredDraft:
        """Move an edit draft onto the build's latest revision, as after a stale-revision 412.

        The draft keeps its changes to fields nobody else changed; fields both sides
        changed take the build's latest value. Rebasing an up-to-date draft changes nothing.
        """
        actor = self._actor
        account_id = actor.require_account_id()
        async with self.factory() as uow:
            current = await uow.submission_drafts.lock_edit(draft_id)
            await self.drafts.get_accessible_in(uow, draft_id, actor)
            await self.permissions.require(actor, BUILD_SUBMISSION_CREATE, uow=uow)
            source = current.edit_source
            if source is None:
                message = "Only drafts that edit a build can be rebased."
                raise ValidationError(message)
            build = await self._require_editable(
                source.build_id, await uow.builds.get_for_update(source.build_id), uow=uow
            )
            if build.revision == source.revision:
                return current
            newer = await self._source_in(uow, build, source, current.snapshot.category)
            rebased = await uow.submission_drafts.rebase_edit(
                draft_id,
                account_id,
                expected_revision=expected_revision,
                source=newer,
                answers=source.rebase(current.snapshot.answers, newer),
                now=Instant.now(),
            )
            await uow.commit()
            return rebased

    async def change_category(self, draft_id: UUID, category: str, *, base_revision: int) -> StoredDraft:
        """Move an edit draft to another category, keeping its changes to the fields both categories have.

        Submitting the draft then moves the build too, or proposes it. Changes nothing when the draft
        already has the category.
        """
        actor = self._actor
        build_category = BuildKind(category)
        async with self.factory() as uow:
            current = await uow.submission_drafts.lock_edit(draft_id)
            await self.drafts.get_accessible_in(uow, draft_id, actor)
            await self.permissions.require(actor, BUILD_SUBMISSION_CREATE, uow=uow)
            source = current.edit_source
            if source is None:
                raise DraftCategoryFixedError
            if current.snapshot.category == category:
                return current
            build = await self._require_editable(
                source.build_id, await uow.builds.get_for_update(source.build_id), uow=uow
            )
            if (
                build.submission_status is BuildStatus.PENDING
                and await self.builds.edit_decision(build, {"category"}, uow=uow) is BuildEditDecision.DENY
            ):
                raise AuthorizationError
            require_revision(Revision(EditTarget.build(build.id), source.revision), build.revision)
            newer = await self._source_in(uow, build, source, category)
            manifest = await self.forms.edit_manifest(locale=None)
            answers = source.rebase(current.snapshot.answers, newer)
            if build_category is not build.category:
                # Tags the new category cannot have become removals, which the submitter sees.
                carried = manifest.carried_answers(category, answers, origin=current.origin)
                answers |= {key: carried[key] for key in ("restrictions", "patterns") if key in carried}
            now = Instant.now()
            moved = await uow.submission_drafts.change_category(
                draft_id,
                category,
                answers,
                source_issues=(),
                base_revision=base_revision,
                updated_at=now,
                expires_at=current.expires_at,
                edit_source=newer,
            )
            await uow.commit()
            return moved

    async def _source_in(
        self, uow: BuildDraftUnitOfWork, build: Build, source: DraftEditSource, category: str
    ) -> DraftEditSource:
        """Read the saved build again as answers to the form of `category`."""
        own = build.category.value
        moved = build if category == own else build.recategorized(BuildKind(category))
        return DraftEditSource(
            build.id,
            build.revision,
            self.public_answers(moved, hidden=(LOCATION_FIELDS | {"credits"}) - source.answers.keys()).answers,
            category=None if category == own else own,
            submission_id=await self._submission_of(uow, build),
        )

    async def finish(
        self,
        draft_id: UUID,
        locale: str | None,
        *,
        expected_revision: int | None = None,
        comment: str | None = None,
        files: EditFileSelection | None = None,
    ) -> DraftEditResult:
        actor = self._actor
        async with self.factory() as uow:
            current = await uow.submission_drafts.lock_edit(draft_id)
            await self.drafts.get_accessible_in(uow, draft_id, actor)
            await self.permissions.require(actor, BUILD_SUBMISSION_CREATE, uow=uow)
            source = current.edit_source
            assert source is not None
            if source.result is not None:
                return source.result
            if expected_revision is not None and current.snapshot.revision != expected_revision:
                raise DraftRevisionConflictError(expected=expected_revision, current=current.snapshot.revision)
            if current.snapshot.status not in {DraftStatus.EDITING, DraftStatus.NEEDS_ATTENTION}:
                raise DraftStateConflictError(current.snapshot.status.value, operation="submit")
            build = await self._require_editable(
                source.build_id, await uow.builds.get_for_update(source.build_id), uow=uow
            )
            expected = Revision(EditTarget.build(build.id), source.revision)
            if build.revision != source.revision:
                saved = await self._source_in(uow, build, source, current.snapshot.category)
                changes = [
                    {"field": key, "before": source.answers.get(key), "after": saved.answers.get(key)}
                    for key in sorted(source.answers.keys() | saved.answers.keys())
                    if source.answers.get(key) != saved.answers.get(key)
                ]
                raise RevisionConflictError(expected, build.revision).with_context(public_context={"changes": changes})
            answers = current.snapshot.answers
            if answers.keys() - source.answers.keys():
                raise AuthorizationError
            assert actor.linked_account_id is not None
            file_edit = await uow.submission_drafts.file_edit(
                draft_id, build.id, files or EditFileSelection(), author_account_id=actor.linked_account_id
            )
            moves = current.snapshot.category != build.category.value
            if answers == source.answers and not moves and file_edit is None:
                result = DraftEditResult(
                    build_id=build.id,
                    revision=build.revision,
                    review_vote_id=None,
                    submission_id=source.submission_id,
                )
                await uow.submission_drafts.finish_edit(draft_id, result, Instant.now())
                await uow.commit()
                return result
            state = BuildState.of(build)
            changeset = state.diff(await self._edited(current, state, build.unresolved, locale))
            if comment:
                changeset["comment"] = comment
            command = EditCommand(BUILD_EDIT, (expected,), EditValues.of(changeset), draft_id)
            prepared = await self.handler.prepare(
                uow, command, draft_owner_id=current.snapshot.owner_account_id, files=file_edit
            )
            revisions = await self.handler.apply(uow, command, prepared) if prepared.changed else prepared.revisions
            result = DraftEditResult(
                build_id=build.id,
                revision=revisions[0].value,
                review_vote_id=prepared.review_vote_id,
                submission_id=prepared.submission_id or source.submission_id,
            )
            await uow.submission_drafts.finish_edit(draft_id, result, Instant.now())
            await uow.commit()
            return result
