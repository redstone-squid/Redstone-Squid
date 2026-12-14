"""The private Discord panel for filling in and submitting a build draft.

A submission draft stores answers keyed by the field IDs of a pinned FormManifest. The
manifest groups fields into sections such as "Name and creators" or "Door size and door type".
The draft panel (DraftEditorScreen) is one message: a row per section listing every answer
in it with an Edit button beside the row, a Files row, and the Submit button.

Editing never replaces that overview:

- A section whose fields all fit a Discord modal (at most five typed fields) opens the
  modal directly.
- A section with catalogue fields, such as patterns or tags, opens a separate private
  message (SectionEditorScreen) with paged selects. Catalogues can hold more than the 25
  options a select menu allows, which a modal cannot hold.
- Files open in their own message too (FilesEditorScreen), and Preview opens a message
  showing the build card other people will see (BuildPreviewScreen).

All of these messages read one DraftWorkspace, so a change made in any of them redraws the
others. The manifest stores a size as three fields, such as capture_width, capture_height,
and capture_depth; the panel shows and edits each triple as one "5 x 7 x 4" value (see
DimensionGroup).

Every save goes through SubmissionDraftService, which checks access and the draft revision
the user was looking at. Pressing Submit asks SubmissionFinalizationService to create the
build. That request can queue the build, wait for files to finish processing, or record
issues for the submitter to fix; the panel shows which of these happened.
"""

import json
import logging
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from enum import Enum, auto
from functools import partial
from typing import TYPE_CHECKING, Any, Literal, Self, cast, override
from uuid import UUID

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid.bot.accounts.identity import ensure_account
from squid.bot.chrome import CHROME
from squid.bot.edit_controller import EditController
from squid.bot.routes import AppRequest, AppRoutes, ScreenUnavailable
from squid.bot.submission import draft_intake
from squid.bot.submission.build_card import BuildCard, CardRenderer
from squid.bot.submission.ui import controls as build_controls
from squid.bot.submission.ui.editor import BuildEditorScreen, EditorSection
from squid.bot.submission.ui.impact import ImpactScreen
from squid.bot.submission.ui.sections import (
    DETAIL_SESSION,
    DIMENSION_GROUPS,
    SectionAnswers,
    closed_detail,
    dimension_groups,
    done_row,
    form_sections,
    problem_text,
)
from squid.bot.utils.accounts import get_or_create_discord_account_id
from squid.core.accounts.domain import IdentityProvider
from squid.core.actors import Actor
from squid.core.builds.domain.compatibility import BuildEditions
from squid.core.builds.form import ChoiceOption, FormField, FormManifest, FormSection, SubmissionOrigin
from squid.core.builds.form.fields import is_empty
from squid.core.errors import AuthorizationError, JSONValue, SquidError
from squid.core.i18n import tr
from squid.core.records.application.preview import RecordPreview
from squid.core.submissions.application import FinalizationJobSnapshot, StoredDraft
from squid.core.submissions.application.attachment_edits import DRAFT_ATTACHMENTS, AttachmentValues, FileMembership
from squid.core.submissions.application.build_target import preview_build
from squid.core.submissions.application.drafts import MAX_DRAFT_EDITORS, DraftRole, draft_actor_id
from squid.core.submissions.application.edits import DRAFT_ANSWERS, answer_values, draft_target
from squid.core.submissions.application.intake import SuppliedAttachment
from squid.core.submissions.application.schematics import DraftEvidence
from squid.core.submissions.domain import DraftStatus
from squid.core.submissions.domain.finalization import (
    FinalizationJobStatus,
    SubmissionAttentionIssue,
    SubmissionAttentionReason,
)
from squid.core.submissions.domain.intake import IntakeStatus
from squid.core.submissions.domain.schematics import DraftSchematicState
from squid.core.submissions.errors import DraftAccessDeniedError, DraftNotFoundError
from squid.core.tags.official import OFFICIAL_TAGS
from squid.runtime import BotApplication
from squid_i18n import NUMBER, Text, md_tr
from squid_reactivity.topics import Topic
from squid_reactivity.transactions import Transaction
from squid_ui.content.text import TextLike, md
from squid_ui.ext.discord.modal import FileField
from squid_ui.ext.discord.target_types import ComponentsV2Target

if TYPE_CHECKING:
    from squid.bot.app import RedstoneSquid

router = AppRoutes()


MAX_FILES_PER_UPLOAD = 4
"""Files accepted by one Add files modal, matching the four file options of /build submit."""


@dataclass(frozen=True, slots=True)
class DraftProjection:
    draft: StoredDraft
    viewer_account_id: int
    attachments: tuple[SuppliedAttachment, ...] = ()
    result: FinalizationJobSnapshot | None = None
    evidence: DraftEvidence | None = None


class Phase(Enum):
    """Where a draft is in the submission lifecycle, as far as the panel is concerned."""

    EDITING = auto()
    """The submitter is filling in answers and has not submitted, or edited after submitting."""
    WAITING_FOR_FILES = auto()
    """Submitted, but finalization waits for attached files to finish processing."""
    NEEDS_CHANGES = auto()
    """Submitted, but finalization recorded issues the submitter must fix first."""
    CREATING = auto()
    """A finalization job is queued or running."""
    DONE = auto()
    """The build was created."""
    EXPIRED = auto()
    """The draft expired before it was submitted."""


EDITABLE_PHASES = frozenset({Phase.EDITING, Phase.WAITING_FOR_FILES, Phase.NEEDS_CHANGES})
_PROCESSING_REASONS = frozenset(
    {SubmissionAttentionReason.SCHEMATIC_PROCESSING, SubmissionAttentionReason.MEDIA_PROCESSING}
)


class DraftWorkspace(sl.Reactive):
    """One open draft, shared by the panel and the editor and preview messages it opens.

    The workspace loads the draft, its files, and its finalization result, and reloads them
    when the draft's topic publishes a change, for example when a background worker finishes
    the build. Every message that reads it redraws after a save, whichever message made it.
    Reads and actions resolve a current Actor so staff authority and account changes survive
    every service call. An account ID alone cannot carry Discord roles or bot ownership.
    """

    notice: sl.TextLike = sl.state("")
    """An error from the last action, shown until the next action replaces it."""
    hallway_report: sl.assets.Asset | None = sl.state(None, opaque=True)
    """Block coordinates for the inference result in the current notice."""
    option_sets: Mapping[str, tuple[ChoiceOption, ...]] = sl.state({})
    """Catalogue options keyed by option source, used for labels and select menus."""

    def __init__(
        self,
        client: RedstoneSquid,
        draft: StoredDraft,
        manifest: FormManifest,
        *,
        changes: Topic,
        render_card: CardRenderer | None = None,
        resolve_actor: Callable[[], Awaitable[Actor]],
        viewer_account_id: int,
    ) -> None:
        self.client = client
        self.resolve_actor = resolve_actor
        self.edits = EditController(client, resolve_actor, self.reload)
        self.manifest = manifest
        self.render_card = render_card
        self.draft_id = draft.snapshot.id
        self.uploads = draft_intake.DraftUploads(self.draft_id, self.edits)
        self._changes = changes
        self._seed: DraftProjection | None = DraftProjection(draft, viewer_account_id)

    @sl.resource(pending=sl.resources.PendingMode.ATOMIC)
    async def projection(self) -> DraftProjection:
        """Reload the draft when durable submission reconciliation publishes a change."""
        self._changes.watch()
        seed, self._seed = self._seed, None
        return seed if seed is not None else await self._read()

    @property
    def loaded(self) -> bool:
        return self.projection.latest_ready is not None or self._seed is not None

    def _current(self) -> DraftProjection:
        if self._seed is not None:
            return self._seed
        if (projection := self.projection.latest_ready) is not None:
            return projection.value
        message = "This draft has not loaded yet."
        raise sl.resources.ResourceNotReadyError(message)

    @property
    def draft(self) -> StoredDraft:
        return self._current().draft

    @property
    def role(self) -> DraftRole:
        return self.draft.role_of(self._current().viewer_account_id)

    @property
    def category(self) -> str:
        return self.draft.snapshot.category

    @property
    def attachments(self) -> tuple[SuppliedAttachment, ...]:
        """Files supplied to the draft, excluding discarded ones."""
        return tuple(item for item in self._current().attachments if item.status is not IntakeStatus.DISCARDED)

    @property
    def result(self) -> FinalizationJobSnapshot | None:
        return self._current().result

    @property
    def editions(self) -> BuildEditions:
        return BuildEditions.from_answers(self.answers)

    @property
    def answers(self) -> dict[str, JSONValue]:
        """Saved answers with the manifest's defaults filled in."""
        return self.manifest.apply_defaults(self.category, self.draft.snapshot.answers, origin=self.draft.origin)

    @property
    def fields(self) -> tuple[FormField, ...]:
        """Fields visible for the current answers and draft origin, in manifest order."""
        answers = self.answers
        return tuple(
            field
            for field in self.manifest.fields_for(self.category)
            if field.id != "ai_generated" and field.is_visible(answers, self.draft.origin)
        )

    @property
    def sections(self) -> tuple[FormSection, ...]:
        """Manifest sections reduced to their visible fields; sections with none are dropped."""
        return form_sections(self.manifest, self.category, self.fields)

    def section(self, section_id: str) -> FormSection | None:
        return next((section for section in self.sections if section.id == section_id), None)

    editing_saved_build = False
    can_nominate_accounts = True

    @property
    def origin(self) -> SubmissionOrigin:
        return self.draft.origin

    @property
    def stored_answers(self) -> Mapping[str, JSONValue]:
        return self.draft.snapshot.answers

    @property
    def revision(self) -> int:
        return self.draft.snapshot.revision

    @property
    def editable(self) -> bool:
        return self.loaded and self.phase in EDITABLE_PHASES

    def history_controls(self) -> tuple[sd.ScreenNode, ...]:
        return self.edits.controls()

    @property
    def phase(self) -> Phase:
        status = self.draft.snapshot.status
        if status is DraftStatus.EXPIRED:
            return Phase.EXPIRED
        if status is DraftStatus.SUBMITTED:
            return Phase.DONE
        if status is DraftStatus.PROCESSING:
            return Phase.CREATING
        if status is DraftStatus.NEEDS_ATTENTION:
            # A retry time means finalization only waits for files and will continue on its own.
            return Phase.WAITING_FOR_FILES if self.draft.preparation_retry_at is not None else Phase.NEEDS_CHANGES
        return Phase.EDITING

    @property
    def issues(self) -> tuple[SubmissionAttentionIssue, ...]:
        """Problems recorded by the last submission, without duplicates.

        Preparation issues are stored on the draft. Issues found while creating the build,
        such as exhausted retries, are stored on the finalization job.
        """
        issues = list(self.draft.preparation_issues)
        result = self.result
        if result is not None and result.status in {FinalizationJobStatus.NEEDS_ATTENTION, FinalizationJobStatus.DEAD}:
            issues.extend(result.issues)
        return tuple(dict.fromkeys(issues))

    def missing_required(self) -> dict[str, int]:
        """Count empty required answers by section, counting each size as one answer."""
        answers = self.answers
        counts = {}
        for section in self.sections:
            missing = {field.id for field in section.fields if field.required and is_empty(answers.get(field.id))}
            for group in dimension_groups(section.fields):
                if missing.intersection(group.field_ids):
                    missing.difference_update(group.field_ids)
                    missing.add(group.key)
            if missing:
                counts[section.id] = len(missing)
        return counts

    async def application(self) -> BotApplication:
        """Open the application acting for the draft's viewer as they are now."""
        return self.client.application_for(await self.resolve_actor())

    async def reload(self) -> None:
        current = await self._read()
        if self._seed is not None:
            self._seed = current
        else:
            self.projection.replace(current)

    async def _read(self) -> DraftProjection:
        actor = await self.resolve_actor()
        application = self.client.application_for(actor)
        draft = await application.submission_drafts.get_accessible(self.draft_id)
        attachments = await application.submission_intake.list(self.draft_id)
        result = await application.submission_finalization.status(self.draft_id)
        evidence = DraftEvidence.assess(draft, None, ())
        if any(file.kind == "schematic" and file.status == IntakeStatus.READY for file in attachments):
            try:
                evidence = await application.submission_schematics.evidence(self.draft_id)
            except Exception:
                logging.getLogger(__name__).exception("Could not check the draft schematic")
                evidence = None
        return DraftProjection(
            draft,
            draft_actor_id(actor),
            attachments,
            result if isinstance(result, FinalizationJobSnapshot) else None,
            evidence,
        )

    async def load_options(self, fields: Iterable[FormField]) -> None:
        """Fetch the current catalogue for each catalogue field, replacing any earlier copy."""
        sources = {field.option_source for field in fields if field.option_source is not None}
        loaded = dict(self.option_sets)
        forms = (await self.application()).submission_forms
        for source in sources:
            loaded[source] = (await forms.options(source, self.category, locale=None)).options
        self.option_sets = loaded

    async def save_values(
        self, transaction: Transaction, values: Mapping[str, JSONValue], *, base_revision: int | None = None
    ) -> None:
        """Save several answers as one change; a failure saves none of them and sets the notice."""
        if not values:
            return
        try:
            await self.edits.bind(
                DRAFT_ANSWERS,
                draft_target(self.draft_id),
                self.draft.snapshot.revision if base_revision is None else base_revision,
            ).save(answer_values(values), tr(t"draft-history-answers = Edit submission answers"))
        except SquidError as error:
            self.notice = error.public_text()
        else:
            self.notice = ""

    async def may_edit(self) -> bool:
        try:
            current = await (await self.application()).submission_drafts.get_accessible(self.draft_id)
        except SquidError:
            return False
        return current.snapshot.status in {DraftStatus.EDITING, DraftStatus.PROCESSING, DraftStatus.NEEDS_ATTENTION}

    async def submit(self) -> None:
        try:
            await (await self.application()).submission_finalization.submit(self.draft_id, locale=None)
        except SquidError as error:
            self.notice = error.public_text()
        else:
            self.notice = ""
            self.edits.forget({draft_target(self.draft_id).identity})
        await self.reload()

    async def add_editor(self, discord_user_id: int) -> None:
        application = await self.application()
        account_id = await get_or_create_discord_account_id(application.accounts, discord_user_id)
        try:
            await application.submission_drafts.add_editor(self.draft_id, account_id)
        except SquidError as error:
            self.notice = error.public_text()
            return
        self.notice = ""
        await self.reload()

    async def remove_editor(self, account_id: int) -> None:
        """Remove an editor. A viewer who removes themselves loses access, so the panel is not reloaded."""
        actor = await self.resolve_actor()
        try:
            await self.client.application_for(actor).submission_drafts.remove_editor(self.draft_id, account_id)
        except SquidError as error:
            self.notice = error.public_text()
            return
        self.notice = ""
        if account_id != draft_actor_id(actor):
            await self.reload()

    async def add_files(self, files: Sequence[sl.forms.UploadedFile], *, base_revision: int | None = None) -> None:
        revision = self.draft.snapshot.revision if base_revision is None else base_revision
        failed = await self.uploads.add(files, revision, tr(t"draft-history-add-files = Add submission files"))
        self.notice = (
            md_tr(
                t"draft-editor-files-failed = {failed} of the files could not be added. "
                t"They are listed under Files so you can replace or remove them.",
            )
            if failed
            else ""
        )

    async def remove_file(self, file_id: UUID) -> None:
        self.hallway_report = None
        await self.edits.bind(DRAFT_ATTACHMENTS, draft_target(self.draft_id), self.draft.snapshot.revision).save(
            AttachmentValues(files=(FileMembership(source_id=file_id, present=False),)).edit_values(),
            tr(t"draft-history-remove-file = Remove submission file"),
        )

    async def use_file(self, file_id: UUID) -> None:
        """Download a file found in the build-log post the draft was inferred from."""
        try:
            await draft_intake.receive_retained_file(await self.application(), self.draft_id, file_id)
        except Exception:
            self.notice = tr(
                t"draft-editor-file-download-failed = The file could not be downloaded. Replace or remove it."
            )
        await self.reload()

    async def infer_schematic(self, transaction: Transaction) -> None:
        """Fill empty answers from the main schematic, retaining the revision reviewed."""
        self.hallway_report = None
        try:
            await self.reload()
            schematics = (await self.application()).submission_schematics
            sources = tuple(source for source in await schematics.list(self.draft_id) if not source.discarded)
            primary = next((source for source in sources if source.primary or len(sources) == 1), None)
            if primary is None:
                self.notice = tr(
                    t"draft-inference-choose-source = Add a schematic under Files and choose the main schematic first."
                )
                return
            result = await schematics.suggestions(self.draft_id, primary.id, empty_only=True)
            if result.state is not DraftSchematicState.READY:
                self.notice = tr(
                    t"draft-inference-not-ready = The schematic is not ready for inference. "
                    t"Check its status under Files, then try again after processing finishes."
                )
                return
            values = {suggestion.field_id: suggestion.value for suggestion in result.suggestions}
            if values:
                await self.save_values(transaction, values, base_revision=result.draft_revision)
                if self.notice:
                    return
            self.notice = (
                tr(
                    t"draft-inference-review = Schematic suggestions filled empty answers. "
                    t"Review the filled answers below. Check that the schematic includes the whole build."
                )
                if values
                else tr(t"draft-inference-no-values = No new answers could be inferred from this schematic.")
            )
            door = result.door
            if door is not None and door.candidates:
                self.hallway_report = sl.file(
                    json.dumps(asdict(door), separators=(",", ":")).encode(),
                    filename=f"hallways-{result.upload_id}.json",
                )
                summaries = []
                if any(item.field_id == "patterns" and item.status == "ambiguous" for item in result.detections):
                    summaries.append(
                        tr(
                            t"draft-hallway-review = Check the possible patterns below. Only shared patterns can be filled."
                        )
                    )
                for hall in door.candidates[:3]:
                    axis = "XYZ"[hall.axis]
                    sizes = ", ".join(f"{w} x {h}" for w, h in sorted(hall.opening_sizes))
                    combinations = sorted({match.pattern_keys for match in hall.patterns})
                    arrangements = " / ".join(
                        " + ".join(tag.name for key in keys if (tag := OFFICIAL_TAGS.get(key)))
                        for keys in combinations
                        if keys
                    )
                    seal = {
                        "sealed": tr(t"draft-hallway-sealed = Sealed"),
                        "passage_remains": tr(t"draft-hallway-passage = An air path remains"),
                        "unknown": tr(t"draft-hallway-seal-unknown = Seal uncertain"),
                    }[hall.seal]
                    count = len(hall.disputed_blocks)
                    summaries.append(
                        tr(
                            t"draft-hallway-candidate = {axis} axis, {sizes}. {seal}. {count} unresolved blocks. {arrangements}"
                        )
                    )
                self.notice = Text.join("\n", (self.notice, *summaries))
            elif door is not None and door.reason:
                self.notice = Text.join("\n", (self.notice, door.reason))
        except SquidError as error:
            self.notice = error.public_text()

    async def make_main_schematic(self, file_id: UUID) -> None:
        self.hallway_report = None
        await self.edits.bind(DRAFT_ATTACHMENTS, draft_target(self.draft_id), self.draft.snapshot.revision).save(
            AttachmentValues(primary=file_id, select_primary=True).edit_values(),
            tr(t"draft-history-primary = Choose primary schematic"),
        )

    async def replace_file(
        self, file_id: UUID, source: sl.forms.UploadedFile, *, base_revision: int | None = None
    ) -> UUID | None:
        """Register hidden replacement bytes, then atomically swap the two references."""
        revision = self.draft.snapshot.revision if base_revision is None else base_revision
        self.hallway_report = None
        replacement = await self.uploads.replace(
            file_id, source, revision, tr(t"draft-history-replace-file = Replace submission file")
        )
        self.notice = (
            tr(t"draft-editor-replacement-failed = The replacement could not be added. Try again or remove it.")
            if replacement is None
            else ""
        )
        return replacement


class DraftRecoveryScreen(sd.Screen[None, Any, "RedstoneSquid"]):
    """Offer recovery without loading the form or its attachments."""

    policy = sd.ResponseSpec(audience="personal")
    mode: str = sl.state("retry")
    notice: sl.TextLike = sl.state("")

    def __init__(self, draft_id: UUID, draft: StoredDraft | None, account_id: int, mode: str) -> None:
        self.draft_id = draft_id
        self.name = str(draft.snapshot.answers.get("display_name") or draft_id) if draft else str(draft_id)
        self.can_delete = draft is not None and draft.viewer(account_id).can_discard
        self.edit = draft is not None and draft.edit_source is not None
        self.mode = mode

    @router.route("/drafts/{draft_id}/recovery")
    @classmethod
    async def open(
        cls, request: AppRequest, draft_id: UUID, mode: Literal["retry", "help", "delete"] = "retry"
    ) -> Self:
        await ensure_account(request)
        return await cls.load(request, draft_id, mode)

    @classmethod
    async def load(cls, request: AppRequest, draft_id: UUID, mode: str) -> Self:
        actor = await request.client.actors.resolve(request)
        try:
            draft = await request.client.application_for(actor).submission_drafts.get_accessible(draft_id)
        except DraftNotFoundError, DraftAccessDeniedError:
            raise ScreenUnavailable(tr(t"navigation-draft-unavailable = That draft is unavailable.")) from None
        except AuthorizationError:
            raise
        except Exception:
            logging.getLogger(__name__).exception("Could not load draft recovery details")
            draft = None
        return cls(draft_id, draft, draft_actor_id(actor), mode)

    @override
    def render(self) -> tuple[sl.LayoutNode[ComponentsV2Target, AppRequest], ...]:
        name, identifier = self.name, str(self.draft_id)
        # The list also links back into this editor.
        from squid.bot.submission.ui.saved_drafts import SavedDraftsScreen

        drafts = sl.routed_action(
            tr(t"draft-recovery-list = My drafts"), SavedDraftsScreen.open_drafts.custom_id(), key="drafts"
        )
        if self.mode == "done":
            return (sl.status(tr(t"draft-recovery-deleted = Draft deleted.")), sl.action_row(drafts))
        retry = sl.routed_action(
            tr(t"draft-recovery-retry = Try again"),
            DraftEditorScreen.open_draft.custom_id(draft_id=self.draft_id),
            key="retry",
        )
        help_action = sl.action(tr(t"draft-recovery-help = Get help"), self._help, key="help")
        if self.mode == "help":
            return (
                sl.paragraph(
                    md_tr(t"draft-recovery-request = I need help with {name} on Discord. Draft ID: {identifier}")
                ),
                sl.action_row(
                    sl.link(
                        tr(t"draft-recovery-community = Open community Discord"),
                        "https://discord.gg/redstone",
                        key="community",
                    ),
                    drafts,
                ),
            )
        delete = tr(t"draft-recovery-delete = Delete draft")
        if self.mode == "delete" and self.can_delete:
            return (
                sl.paragraph(md_tr(t"draft-recovery-confirm = Permanently delete the answers and files in {name}?")),
                *(
                    (sl.paragraph(tr(t"draft-recovery-published = Your published build will stay in the catalogue.")),)
                    if self.edit
                    else ()
                ),
                sl.status(self.notice)
                if self.notice
                else sl.paragraph(tr(t"draft-recovery-final = This cannot be undone.")),
                sl.action_row(
                    sl.action(tr(t"draft-recovery-keep = Keep draft"), self._back, key="keep"),
                    sl.action(delete, self._delete, key="confirm"),
                    help_action,
                ),
            )
        return (
            sl.paragraph(md_tr(t"draft-recovery-failed = Could not open {name}.")),
            sl.action_row(
                retry,
                help_action,
                *((sl.action(delete, self._confirm, key="delete"),) if self.can_delete else ()),
                drafts,
            ),
        )

    async def _help(self, event: sd.PressEvent[RedstoneSquid]) -> None:
        self.mode = "help"

    async def _back(self, event: sd.PressEvent[RedstoneSquid]) -> None:
        self.mode = "retry"

    async def _confirm(self, event: sd.PressEvent[RedstoneSquid]) -> None:
        self.mode = "delete"

    async def _delete(self, event: sd.PressEvent[RedstoneSquid]) -> None:
        await event.acknowledge()
        actor = await event.context.client.actors.resolve(event.context, refresh=True)
        try:
            await event.context.client.application_for(actor).submission_drafts.delete(self.draft_id)
        except SquidError as error:
            self.notice = error.public_text()
        except Exception:
            logging.getLogger(__name__).exception("Could not delete draft")
            self.notice = tr(t"draft-recovery-delete-failed = Could not delete this draft. Try again or get help.")
        else:
            self.mode = "done"


class DraftEditorScreen(BuildEditorScreen[None, DraftWorkspace]):
    """The draft panel: an overview of every section, then Submit.

    Before submission it lists answers with Edit buttons. Afterwards it shows progress and a
    read-only summary, ending with a link to edit the created build.
    """

    # live_updates redraws the panel for changes made elsewhere: editor messages, or finalization
    # through the draft's topic. retain_routed_on_timeout keeps Reopen usable after it expires.
    policy = sd.ResponseSpec(
        audience="personal",
        timeout=600,
        live_updates=True,
        retain_routed_on_timeout=True,
        session=sd.SessionSpec("draft"),
    )

    def __init__(self, workspace: DraftWorkspace) -> None:
        self.session_id: UUID | None = None
        super().__init__(workspace)

    @classmethod
    async def load(
        cls,
        client: RedstoneSquid,
        draft_id: UUID,
        *,
        changes: Topic,
        render_card: CardRenderer | None = None,
        resolve_actor: Callable[[], Awaitable[Actor]],
        notice: sl.TextLike = "",
    ) -> Self:
        """Open the saved answers in the current editor.

        Catalogue options are loaded up front so the summary can show their labels.

        Args:
            render_card: Draws the build card for Preview; without it the panel has no Preview button.
            notice: Text shown at the top of the panel until the submitter's next action, such as
                command options that could not be used.

        Raises:
            ValueError: This server can no longer read the draft's form revision.
        """
        actor = await resolve_actor()
        application = client.application_for(actor)
        draft = await application.submission_drafts.open_editor(draft_id)
        manifest = await application.submission_forms.manifest_revision(
            draft.snapshot.schema_id, draft.snapshot.schema_revision, locale=None
        )
        if manifest is None:
            message = "This draft's form revision is unavailable."
            raise ValueError(message)
        workspace = DraftWorkspace(
            client,
            draft,
            manifest,
            changes=changes,
            render_card=render_card,
            resolve_actor=resolve_actor,
            viewer_account_id=draft_actor_id(actor),
        )
        await workspace.reload()
        await workspace.load_options(workspace.fields)
        workspace.notice = notice
        return cls(workspace)

    @router.route("/drafts/{draft_id}")
    @classmethod
    async def open_draft(
        cls, request: AppRequest, draft_id: UUID, session: UUID | None = None
    ) -> Self | DraftRecoveryScreen | None:
        """Open one of the opener's drafts."""
        resolve_actor = partial(request.client.actors.bind_request_actor, request, session, f"draft:{draft_id}")
        await ensure_account(request, resolve_actor=resolve_actor)
        try:
            screen = await cls.load(
                request.client,
                draft_id,
                changes=request.client.topic_bus.topic("submission_draft", str(draft_id)),
                resolve_actor=resolve_actor,
                render_card=partial(BuildCard.for_invocation, request.client),
            )
        except DraftNotFoundError, DraftAccessDeniedError:
            raise ScreenUnavailable(tr(t"navigation-draft-unavailable = That draft is unavailable.")) from None
        except AuthorizationError:
            raise
        except Exception:
            if session is not None:
                raise
            logging.getLogger(__name__).exception("Could not open draft %s", draft_id)
            return await DraftRecoveryScreen.load(request, draft_id, "retry")
        screen.session_id = session
        key = (request.user.id, str(draft_id))
        screen.session_key = sd.SessionKey.custom("draft", key if session is None else (*key, str(session)))
        return screen

    @override
    def render(self) -> tuple[sd.ScreenNode, ...]:
        ws = self.workspace
        if self.expired or not ws.loaded:
            message = (
                tr(t"draft-editor-expired = This panel has closed. Your answers are saved.")
                if self.expired
                else tr(t"draft-editor-load-failed = Could not load your draft.")
            )
            return (
                sl.status(message),
                sl.actions(
                    sl.routed_action(
                        tr(t"draft-editor-reopen = Reopen draft"),
                        DraftEditorScreen.open_draft.custom_id(draft_id=ws.draft_id, session=self.session_id),
                        key="reopen",
                    ),
                    key="draft-reopen",
                    overflow="menu",
                ),
            )
        phase = ws.phase
        children: list[Any] = [_header(ws, phase), sl.divider().keep_with_next()]
        children.extend(self._overview(phase) if phase in EDITABLE_PHASES else self._summary(phase))
        accent = {
            Phase.EDITING: sl.AccentRole.BRAND,
            Phase.WAITING_FOR_FILES: sl.AccentRole.BRAND,
            Phase.NEEDS_CHANGES: sl.Tone.WARNING,
            Phase.CREATING: sl.AccentRole.BRAND,
            Phase.DONE: sl.Tone.SUCCESS,
            Phase.EXPIRED: sl.Tone.DANGER,
        }[phase]
        return (sl.section(*children, accent=accent), *ws.edits.controls())

    def _checks(self) -> Text:
        ws = self.workspace
        lines: list[TextLike] = []
        if not ws.attachments and not ws.answers.get("links") and not ws.draft.source_messages:
            lines.append(
                tr(t"draft-check-proof = Add a video, screenshot or schematic so reviewers can verify the build.")
            )
        if ws.answers.get("completion_date") and not ws.answers.get("completion_evidence"):
            lines.append(tr(t"draft-check-date = Add a source for the completion date."))
        answers = ws.answers
        if ws.category == "door" and not answers.get("door_expansion"):
            dimensions = [answers.get(field) for field in ("capture_width", "capture_height", "capture_depth")]
            if (answers.get("dimensions_approximate") or None in dimensions) and (
                not answers.get("reported_volume") or answers.get("reported_volume_approximate")
            ):
                lines.append(
                    tr(
                        t"draft-check-volume = For a smallest record, choose Measure volume under Door type and size or provide an exact volume."
                    )
                )
        evidence = ws._current().evidence
        if evidence is None:
            lines.append(tr(t"draft-check-failed = Schematic checks unavailable."))
        else:
            if evidence.matching_builds:
                matches = ", ".join(f"#{identifier}" for identifier in evidence.matching_builds)
                lines.append(tr(t"draft-check-duplicates = Possible duplicate · compare the schematic with {matches}."))
            lines.extend(
                tr(t"draft-check-conflict = Check restrictions · {claim} conflicts with {other}.")
                for claim, other in evidence.conflicts
            )
            if metrics := evidence.measurements:
                size = metrics.dimensions
                dimensions = f"{size.width} x {size.height} x {size.length}"
                count = metrics.block_count
                lines.append(tr(t"draft-check-bounds = Schematic X x Y x Z · {dimensions} · {count} non-air blocks"))
                if any(
                    ws.answers.get(key) not in (None, value)
                    for key, value in (
                        ("capture_width", size.width),
                        ("capture_height", size.height),
                        ("capture_depth", size.length),
                    )
                ):
                    lines.append(tr(t"draft-check-size = Build dimensions differ. Check the selection and axis order."))
        return Text.join("\n", lines)

    def _overview(self, phase: Phase) -> list[Any]:
        """Page through draft sections while keeping submission actions visible."""
        ws = self.workspace
        answers = SectionAnswers(ws)
        sections = self.section_overview([EditorSection(section.id, answers.text(section)) for section in ws.sections])
        attachments = ws.attachments
        file_summary = _files_text(ws, files=attachments[:5])
        if (count := len(attachments) - 5) > 0:
            file_summary = Text.join("\n", (file_summary, CHROME.and_n_more(count)))
        files: list[Any] = [
            sl.cluster(
                sl.paragraph(file_summary).truncate(),
                sl.action_row(
                    sl.action(tr(t"draft-editor-edit = Edit"), self._open_files, key="edit_files")
                    if ws.attachments
                    else sl.action(tr(t"draft-editor-add-files = Add files"), self._add_files, key="add_files")
                ),
                key="draft-files",
            ).unbreakable()
        ]
        if any(file.kind == "schematic" for file in ws.attachments):
            files.append(
                sl.actions(
                    sl.action(
                        tr(t"draft-inference-action = Infer from schematic"),
                        self._infer_schematic,
                        key="infer_schematic",
                    ),
                    key="draft-inference-actions",
                    overflow="menu",
                )
            )
        if ws.notice and ws.hallway_report is not None:
            files.append(
                sl.download(
                    ws.hallway_report,
                    label=tr(t"draft-hallway-download = Hallway candidates and block coordinates"),
                    key="hallway-report",
                )
            )
        children: list[Any] = [
            sl.paginated(*sections, sl.stack(*files).unbreakable(), key="draft-sections", title=""),
        ]
        preview = ws.render_card is not None and sl.action(
            tr(t"draft-editor-preview = Preview"), self._preview, key="preview"
        )
        site_url = ws.client.notification_site_url
        web_link = site_url is not None and sl.link(
            tr(t"draft-editor-web = Continue draft on web"),
            f"{site_url}/drafts/{ws.draft.snapshot.id}",
            key="continue-web",
        )
        if phase is Phase.WAITING_FOR_FILES:
            children.extend(
                (
                    sl.paragraph(tr(t"draft-editor-waiting-hint = This message updates when your files are ready.")),
                    sl.actions(
                        preview,
                        sl.action(tr(t"draft-editor-refresh = Refresh"), self._refresh, key="refresh"),
                        web_link,
                        key="draft-waiting-actions",
                        overflow="menu",
                    ),
                )
            )
            return children
        missing = ws.missing_required()
        owner_submits = ws.role is DraftRole.EDITOR
        if missing:
            count = sum(missing.values())
            section = next(section.title for section in ws.sections if section.id in missing)
            footer = md_tr(
                t"""
                draft-editor-required-next = {{ {NUMBER(count)} ->
                    [one] One required field is empty. Choose **Edit** under **{section}**.
                   *[other] {NUMBER(count)} required fields are empty. Choose **Edit** under **{section}**.
                }}
                """,
            )
        elif phase is Phase.NEEDS_CHANGES:
            footer = (
                tr(t"draft-editor-retry-owner = Ask the owner to resubmit after the problems above are resolved.")
                if owner_submits
                else tr(t"draft-editor-retry = Submit again after resolving the problems above.")
            )
        elif owner_submits:
            footer = tr(t"draft-editor-owner-submits = Ready. Only the draft's owner can submit it.")
        else:
            footer = tr(t"draft-editor-ready = Ready to submit.")
        children.extend(
            (
                sl.paragraph(Text.join("\n", (checks, footer)) if (checks := self._checks()) else footer),
                sl.actions(
                    not owner_submits
                    and sl.action(
                        tr(t"draft-editor-submit = Submit draft"),
                        self._submit,
                        key="submit",
                        tone=sl.Tone.SUCCESS,
                        available=not missing,
                    ),
                    preview,
                    ws.category in {"door", "extender", "entrance", "utility"}
                    and sl.action(tr(t"record-impact-action = Record impact"), self._impact, key="impact"),
                    ws.draft.edit_source is None
                    and sl.action(tr(t"draft-editor-editors = Editors"), self._open_editors, key="editors"),
                    web_link,
                    key="draft-submit-actions",
                    overflow="menu",
                ),
            )
        )
        return children

    def _summary(self, phase: Phase) -> list[Any]:
        """Read-only answers for phases where the draft can no longer be edited."""
        ws = self.workspace
        answers = SectionAnswers(ws)
        children: list[Any] = [sl.paragraph(answers.text(section)).truncate() for section in ws.sections]
        children.append(sl.paragraph(_files_text(ws)).truncate())
        if phase is Phase.CREATING:
            children.extend(
                (
                    sl.divider().keep_with_next(),
                    sl.actions(
                        sl.action(tr(t"draft-editor-refresh = Refresh"), self._refresh, key="refresh"),
                        key="draft-creating-actions",
                        overflow="menu",
                    ),
                )
            )
        elif phase is Phase.DONE and ws.result is not None and ws.result.result is not None:
            children.extend(
                (
                    sl.divider().keep_with_next(),
                    sl.actions(
                        sl.routed_action(
                            tr(t"draft-editor-edit-build = Edit build"),
                            build_controls.edit_build.custom_id(
                                build_id=ws.result.result.build_id, session=self.session_id
                            ),
                            key="edit_build",
                        ),
                        key="draft-done-actions",
                        overflow="menu",
                    ),
                )
            )
        return children

    async def _open_files(self, event: sd.PressEvent) -> None:
        await self.open_child(event, FilesEditorScreen(self.workspace), on_result=self._child_closed)

    async def _add_files(self, event: sd.PressEvent) -> None:
        await present_add_files(self.workspace, event)

    async def _impact(self, event: sd.PressEvent) -> None:
        async def load() -> RecordPreview:
            ws = self.workspace
            draft = ws.draft
            return await (await ws.application()).record_previews.draft(draft.snapshot.id)

        await self.open_child(event, ImpactScreen(load), on_result=self._child_closed)

    async def _preview(self, event: sd.PressEvent) -> None:
        await self.open_child(event, BuildPreviewScreen(self.workspace), on_result=self._child_closed)

    async def _open_editors(self, event: sd.PressEvent) -> None:
        screen = DraftEditorsScreen(self.workspace)
        await screen.load_names()
        await self.open_child(event, screen, on_result=self._child_closed)

    async def _infer_schematic(self, event: sd.PressEvent) -> None:
        await event.acknowledge()
        await self.workspace.infer_schematic(event.transaction)

    async def _refresh(self, event: sd.PressEvent) -> None:
        await self.workspace.reload()

    async def _submit(self, event: sd.PressEvent) -> None:
        await event.acknowledge()
        await self.workspace.submit()


class FilesEditorScreen(sd.Screen[None]):
    """A private message for adding, replacing, and removing the draft's files."""

    policy = sd.ResponseSpec(audience="personal", timeout=600, live_updates=True, session=DETAIL_SESSION)
    selected_file: str | None = sl.state(None)

    def __init__(self, workspace: DraftWorkspace) -> None:
        self.session_id: UUID | None = None
        self.workspace = workspace

    @override
    def render(self) -> tuple[sd.ScreenNode, ...]:
        ws = self.workspace
        if (closed := closed_detail(self, ws)) is not None:
            return closed
        files = ws.attachments
        selected = next((item for item in files if str(item.id) == self.selected_file), None)
        children: list[Any] = [sl.heading(tr(t"draft-editor-files-heading = Files"))]
        if ws.notice:
            children.append(sl.paragraph(t"⚠️ {ws.notice}"))
        schematic_count = sum(item.kind == "schematic" for item in files)
        if schematic_count > 1:
            children.append(
                sl.paragraph(
                    tr(
                        t"draft-editor-main-schematic-help = Choose which schematic to use for this build's preview and schematic tools. Select that file below, then choose Use as main schematic."
                    )
                )
            )
        if files:
            pages: list[sd.ScreenNode] = []
            for start in range(0, len(files), 5):
                shown = files[start : start + 5]
                active = selected if selected in shown else None
                content: list[sd.ScreenNode] = [
                    sl.paragraph(_files_text(ws, files=shown, heading=False)),
                    sl.choices(
                        *(sl.choice(item.filename[:100], key=str(item.id)) for item in shown),
                        on_change=self._select_file,
                        selection=(str(active.id),) if active is not None else (),
                        key=f"file-{start}",
                        placeholder=tr(t"draft-editor-choose-file = Choose a file to manage…"),
                    ),
                ]
                if active is not None:
                    content.append(self._file_actions(active, schematic_count))
                pages.append(sl.stack(*content).unbreakable())
            children.append(sl.paginated(*pages, key="files", page_size=1))
        else:
            children.append(sl.paragraph(_files_text(ws, heading=False)))
        children.extend(
            (
                sl.divider().keep_with_next(),
                done_row(
                    self._done,
                    sl.action(tr(t"draft-editor-add-files = Add files"), self._add_files, key="add_files"),
                ),
            )
        )
        return (sl.section(*children, accent=sl.AccentRole.BRAND), *self.workspace.edits.controls())

    def _file_actions(self, selected: SuppliedAttachment, schematic_count: int) -> sd.ScreenNode:
        return sl.actions(
            selected.source is not None
            and selected.status is IntakeStatus.PENDING
            and sl.action(tr(t"draft-editor-use-file = Use this file"), self._use_file, key="use_file"),
            sl.action(tr(t"draft-editor-replace-file = Replace"), self._replace_file, key="replace_file"),
            sl.action(
                tr(t"draft-editor-remove-file = Remove"),
                self._remove_file,
                key="remove_file",
                tone=sl.Tone.DANGER,
            ),
            selected.kind == "schematic"
            and selected.status is IntakeStatus.READY
            and schematic_count > 1
            and sl.action(
                tr(t"draft-editor-main-schematic = Use as main schematic"),
                self._make_main_schematic,
                key="main_schematic",
            ),
            key="file-actions",
            overflow="menu",
        )

    def _selected_id(self) -> UUID | None:
        """The selected file, if it is still on the draft."""
        if any(str(item.id) == self.selected_file for item in self.workspace.attachments):
            return UUID(cast(str, self.selected_file))
        return None

    async def _select_file(self, event: sl.ChoiceEvent) -> None:
        self.selected_file = event.selected[0] if event.selected else None

    async def _add_files(self, event: sd.PressEvent) -> None:
        await present_add_files(self.workspace, event)

    async def _remove_file(self, event: sd.PressEvent) -> None:
        if (file_id := self._selected_id()) is not None:
            await self.workspace.remove_file(file_id)
            self.selected_file = None

    async def _use_file(self, event: sd.PressEvent) -> None:
        if (file_id := self._selected_id()) is not None:
            await event.acknowledge()
            await self.workspace.use_file(file_id)

    async def _make_main_schematic(self, event: sd.PressEvent) -> None:
        if (file_id := self._selected_id()) is not None:
            await self.workspace.make_main_schematic(file_id)

    async def _replace_file(self, event: sd.PressEvent) -> None:
        file_id = self._selected_id()
        if file_id is None:
            return

        revision = self.workspace.draft.snapshot.revision

        async def supplied(event: sl.SubmitEvent) -> None:
            source = event.values.get("file")
            if isinstance(source, sl.forms.UploadedFile):
                new_id = await self.workspace.replace_file(file_id, source, base_revision=revision)
                if new_id is not None:
                    self.selected_file = str(new_id)

        await event.present_form(
            sl.forms.FormSpec[sd.Request[Any, Any]](
                tr(t"draft-editor-replace-title = Replace file"),
                (FileField(key="file", label=tr(t"draft-editor-replacement-label = New file"), minimum=1, maximum=1),),
            ),
            key="replace-file",
            on_submit=supplied,
        )

    async def _done(self, event: sd.PressEvent) -> None:
        self.complete(event, None)


class DraftEditorsScreen(sd.Screen[None]):
    """A private message listing who can edit the draft, where the owner invites and removes editors."""

    policy = sd.ResponseSpec(audience="personal", timeout=600, live_updates=True, session=DETAIL_SESSION)
    names: Mapping[int, TextLike] = sl.state({})
    left: bool = sl.state(False)

    def __init__(self, workspace: DraftWorkspace) -> None:
        self.session_id: UUID | None = None
        self.workspace = workspace

    async def load_names(self) -> None:
        """Name each account by its Discord mention, or by another identity's display name."""
        accounts = await (await self.workspace.application()).accounts.get_accounts(
            tuple(self.workspace.draft.account_ids)
        )
        names: dict[int, TextLike] = {}
        for account_id, account in accounts.items():
            discord = account.identities_for(IdentityProvider.DISCORD)
            shown = next((identity.display_name for identity in account.identities if identity.display_name), None)
            names[account_id] = sl.mention(int(discord[0].subject)) if discord else (shown or "?")
        self.names = names

    @override
    def render(self) -> tuple[sd.ScreenNode, ...]:
        ws = self.workspace
        if self.left:
            return (sl.status(tr(t"draft-editors-left = You left this draft. You can dismiss this message.")),)
        if (closed := closed_detail(self, ws)) is not None:
            return closed
        draft = ws.draft
        manages = ws.role is not DraftRole.EDITOR
        owner = self.names.get(draft.snapshot.owner_account_id, "?")
        children: list[Any] = [
            sl.heading(tr(t"draft-editors-heading = Editors")),
            sl.paragraph(
                md_tr(
                    t"draft-editors-help = Editors can change answers and files. Only the owner, {owner}, "
                    t"can submit or discard the draft. Editors lose access once it is submitted."
                )
            ),
        ]
        if ws.notice:
            children.append(sl.paragraph(t"⚠️ {ws.notice}"))
        editors = sorted(draft.editor_account_ids)
        if not editors:
            children.append(sl.paragraph(tr(t"draft-editors-none = Nobody else can edit this draft yet.")))
        for account_id in editors:
            name = self.names.get(account_id, "?")
            children.append(
                sl.cluster(
                    sl.paragraph(name),
                    sl.action_row(
                        sl.action(
                            tr(t"draft-editors-remove = Remove"),
                            partial(self._remove, account_id),
                            key=f"remove-{account_id}",
                        )
                    ),
                ).unbreakable()
                if manages
                else sl.paragraph(name)
            )
        if manages and len(editors) < MAX_DRAFT_EDITORS:
            children.append(
                sl.entity_picker(
                    key="draft-editor-invite",
                    entity_type=sl.entity.EntityType.USER,
                    on_change=self._invite,
                    placeholder=tr(t"draft-editors-invite = Invite a Discord user to edit…"),
                )
            )
        children.extend(
            (
                sl.divider().keep_with_next(),
                done_row(
                    self._done,
                    *(
                        ()
                        if manages
                        else (
                            sl.action(
                                tr(t"draft-editors-leave = Leave draft"), self._leave, key="leave", tone=sl.Tone.DANGER
                            ),
                        )
                    ),
                ),
            )
        )
        return (sl.section(*children, accent=sl.AccentRole.BRAND),)

    async def _invite(self, event: sl.EntityEvent[sd.Request]) -> None:
        target = event.selected[0]
        if isinstance(target.id, int):
            await self.workspace.add_editor(target.id)
            await self.load_names()

    async def _remove(self, account_id: int, event: sd.PressEvent) -> None:
        await self.workspace.remove_editor(account_id)

    async def _leave(self, event: sd.PressEvent) -> None:
        await self.workspace.remove_editor(self.workspace._current().viewer_account_id)
        self.left = not self.workspace.notice

    async def _done(self, event: sd.PressEvent) -> None:
        self.complete(event, None)


class BuildPreviewScreen(sd.Screen[None]):
    """A private message showing the card other people will see once the draft is submitted.

    The card is drawn by the same renderer as posted builds, from preview_build, and redraws
    whenever the draft changes. Images and schematics are not shown: they attach to the build
    only when it is created.
    """

    policy = sd.ResponseSpec(
        audience="personal", timeout=600, live_updates=True, session=sd.SessionSpec("draft-preview")
    )

    def __init__(self, workspace: DraftWorkspace) -> None:
        self.session_id: UUID | None = None
        self.workspace = workspace

    @sl.resource
    async def card(self) -> sd.ScreenNode | None:
        """The rendered card, or None while the answers its title needs are missing."""
        ws = self.workspace
        answers = ws.manifest.visible_answers(ws.category, ws.draft.snapshot.answers, origin=ws.draft.origin)
        definitions = {
            definition.stable_key: definition for definition in await (await ws.application()).tags.public_definitions()
        }
        build = preview_build(ws.category, answers, definitions, ai_generated=ws.draft.ingested)
        if build is None or ws.render_card is None:
            return None
        build.predecessor_id = ws.draft.predecessor_id
        build.iteration_note = ws.draft.iteration_note
        return ws.render_card(build.copy_for_edit(source_messages=ws.draft.source_messages))

    @override
    def render(self) -> tuple[sd.ScreenNode, ...]:
        intro = sl.paragraph(
            md_tr(
                t"draft-editor-preview-intro = **Preview** · This is the card others will see once you submit. "
                t"It updates as you edit; images and schematics appear after submission.",
            )
        )
        latest = self.card.latest_ready
        if isinstance(self.card.status, sl.resources.Failed):
            if latest is not None and latest.value is not None:
                return (
                    intro,
                    sl.note(
                        tr(t"draft-editor-preview-stale = Could not refresh the preview. Showing the previous card.")
                    ),
                    latest.value,
                )
            return (intro, sl.paragraph(tr(t"draft-editor-preview-failed = The preview could not be drawn.")))
        if latest is None:
            return (intro, sl.status(tr(t"draft-editor-preview-loading = Drawing the preview…")))
        if latest.value is None:
            return (intro, sl.note(tr(t"draft-editor-preview-empty = No preview is available yet.")))
        return (intro, latest.value)


# Text shared by the panel and its editor messages


def _header(ws: DraftWorkspace, phase: Phase) -> Any:
    """Title, a sentence about the current phase, and any problems to fix."""
    category = ws.manifest.category(ws.category).label
    match phase:
        case Phase.CREATING:
            title = md_tr(t"draft-editor-title-creating = ## Submitting your build · {category}")
        case Phase.DONE:
            title = md_tr(t"draft-editor-title-done = ## Build submitted · {category}")
        case Phase.EXPIRED:
            title = md_tr(t"draft-editor-title-expired = ## Draft expired · {category}")
        case _:
            title = md_tr(t"draft-editor-title-editing = ## Build draft · {category}")
    match phase:
        case Phase.EDITING if ws.draft.expires_at is not None:
            expires = ws.draft.expires_at.to_stdlib()
            status = md_tr(
                t"""
                draft-editor-status-editing =
                    Your answers are saved as you go.
                    -# Reopen this draft with `/build drafts` until {expires}.
                """,
            )
        case Phase.EDITING:
            status = md_tr(
                t"draft-editor-status-editing-kept = Your answers are saved as you go.",
            )
        case Phase.WAITING_FOR_FILES:
            status = md_tr(
                t"draft-editor-status-waiting = ⏳ **Submitted. Waiting for your files to finish processing.** "
                t"The submission continues on its own once they are ready. "
                t"Editing answers or files will require resubmission.",
            )
        case Phase.NEEDS_CHANGES:
            status = md_tr(
                t"draft-editor-status-needs-changes = ⚠️ **Your draft needs changes.** "
                t"Review the problems below before resubmitting.",
            )
        case Phase.CREATING:
            status = tr(
                t"draft-editor-status-creating = ⏳ Creating your build. "
                t"This usually takes under a minute; this message updates when it is done."
            )
        case Phase.DONE:
            result = ws.result.result if ws.result is not None else None
            status = (
                md_tr(
                    t"draft-editor-status-done = ✅ Your build was saved as **#{(build_id := result.build_id)!s}** "  # noqa: F841 - captured text identifier
                    t"and is now pending review. You can still edit it while it waits.",
                )
                if result is not None
                else tr(t"draft-editor-status-done-unknown = ✅ Your build was saved and is now pending review.")
            )
        case Phase.EXPIRED:
            status = md_tr(
                t"draft-editor-status-expired = This draft expired before it was submitted. "
                t"Start a new one with `/build submit`; your answers are listed below for reference.",
            )
    lines: list[TextLike] = [title, status]
    if predecessor := ws.draft.predecessor_id:
        note = ws.draft.iteration_note or ""
        lines.append(md_tr(t"variation-draft = Based on #{predecessor!s} · {note}"))
    if ws.role is DraftRole.EDITOR and phase in EDITABLE_PHASES:
        lines.append(tr(t"draft-editor-collaborator = You can edit this draft. The owner submits it."))
    issues = [
        issue for issue in ws.issues if phase is not Phase.WAITING_FOR_FILES or issue.reason not in _PROCESSING_REASONS
    ]
    if phase in {Phase.NEEDS_CHANGES, Phase.WAITING_FOR_FILES} and issues:
        labels = {field.id: field.label for field in ws.manifest.fields_for(ws.category)}
        lines.extend(Text(t"- {_issue_text(issue, labels)}") for issue in issues)
    if ws.notice:
        lines.append(Text(t"⚠️ {ws.notice}"))
    return sl.paragraph(Text.join("\n", lines)).truncate()


def _files_text(ws: DraftWorkspace, *, files: Sequence[SuppliedAttachment] | None = None, heading: bool = True) -> Text:
    """List each file with its kind, adding a status only when the file needs attention."""
    lines: list[TextLike] = [md_tr(t"draft-editor-files-title = **Files**")] if heading else []
    editable = ws.phase in EDITABLE_PHASES
    if files is None:
        files = ws.attachments
    if not files:
        lines.append(
            md_tr(
                t"draft-editor-files-empty = *No files yet. Add your schematic and any images or videos.*",
            )
            if editable
            else md_tr(t"draft-editor-files-none = *No files.*")
        )
    for item in files:
        kind = {
            "schematic": tr(t"draft-editor-file-kind-schematic = Schematic"),
            "image": tr(t"draft-editor-file-kind-image = Image"),
            "video": tr(t"draft-editor-file-kind-video = Video"),
        }.get(item.kind, tr(t"draft-editor-file-kind-unknown = Unsupported file type"))
        status: TextLike | None
        match item.status:
            case IntakeStatus.READY:
                status = None
            case IntakeStatus.FAILED if editable:
                status = tr(t"draft-editor-file-failed = ⚠️ Upload failed. Replace or remove it.")
            case IntakeStatus.FAILED:
                status = tr(t"draft-editor-file-failed-final = ⚠️ Upload failed")
            case _ if item.source is not None and editable:
                status = tr(t"draft-editor-file-not-added = Not added yet. Choose it under Edit to use it.")
            case _ if item.source is not None:
                status = tr(t"draft-editor-file-not-used = Not used")
            case _:
                status = tr(t"draft-editor-file-uploading = Uploading…")
        # Escaped text, not a code span: Discord shows escape backslashes inside code spans literally.
        parts: list[TextLike] = [md(t"**{item.filename}**"), kind]
        if status is not None:
            parts.append(status)
        lines.append(Text.join(" · ", parts))
    return Text.join("\n", lines)


def field_names(manifest: FormManifest, category: str, field_ids: Iterable[str]) -> Text:
    """Join field labels for a sentence, naming each group of dimensions once."""
    labels = {field.id: field.label for field in manifest.fields_for(category)}
    names: list[TextLike] = []
    for field_id in field_ids:
        group = next((group for group in DIMENSION_GROUPS if field_id in group.field_ids), None)
        name = group.label if group is not None else md(t"{(labels.get(field_id, field_id))}")
        if name not in names:
            names.append(name)
    return Text.join(", ", names)


# Modals


async def present_add_files(ws: DraftWorkspace, event: sd.PressEvent) -> None:
    """Show a modal accepting up to MAX_FILES_PER_UPLOAD files and attach them to the draft."""

    revision = ws.draft.snapshot.revision

    async def supplied(event: sl.SubmitEvent) -> None:
        uploaded = event.values.get("files")
        files = uploaded if isinstance(uploaded, tuple) else (uploaded,) if uploaded is not None else ()
        await ws.add_files(
            tuple(item for item in files if isinstance(item, sl.forms.UploadedFile)), base_revision=revision
        )

    await event.present_form(
        sl.forms.FormSpec[sd.Request[Any, Any]](
            tr(t"draft-editor-add-files = Add files"),
            (
                FileField(
                    key="files",
                    label=tr(t"draft-editor-files-label = Schematic, images, or videos"),
                    minimum=1,
                    maximum=MAX_FILES_PER_UPLOAD,
                ),
            ),
        ),
        key="add-files",
        on_submit=supplied,
    )


_FIELD_REASONS = frozenset(
    {
        SubmissionAttentionReason.REQUIRED,
        SubmissionAttentionReason.WRONG_TYPE,
        SubmissionAttentionReason.REQUIRED_VALUE,
        SubmissionAttentionReason.BELOW_MINIMUM,
        SubmissionAttentionReason.ABOVE_MAXIMUM,
        SubmissionAttentionReason.TOO_SHORT,
        SubmissionAttentionReason.TOO_LONG,
        SubmissionAttentionReason.TOO_FEW_ITEMS,
        SubmissionAttentionReason.TOO_MANY_ITEMS,
        SubmissionAttentionReason.UNKNOWN_OPTION,
        SubmissionAttentionReason.INCOMPATIBLE_EDITION,
        SubmissionAttentionReason.UNKNOWN_FIELD,
    }
)


def _issue_text(issue: SubmissionAttentionIssue, labels: Mapping[str, str]) -> TextLike:
    """Explain one submission issue as a line the submitter can act on.

    Field problems read "Label: problem". Issues about files or the submission as a whole
    have no field label, so they get a full sentence instead.
    """
    if issue.reason in _FIELD_REASONS:
        label = labels.get(issue.field_id, issue.field_id)
        return Text(t"{label}: {problem_text(issue.reason)}")
    match issue.reason:
        case SubmissionAttentionReason.SCHEMA_UNSUPPORTED:
            return md_tr(
                t"draft-editor-issue-schema-unsupported = This draft uses an old version of the form. "
                t"Choose Get help in `/build drafts`.",
            )
        case SubmissionAttentionReason.SCHEMATIC_REQUIRED:
            return md_tr(t"draft-editor-issue-schematic-required = Add a schematic under **Files**.")
        case SubmissionAttentionReason.SCHEMATIC_PROCESSING:
            return tr(t"draft-editor-issue-schematic-processing = Your schematic is still being processed.")
        case SubmissionAttentionReason.SCHEMATIC_REJECTED:
            return md_tr(
                t"draft-editor-issue-schematic-rejected = Your schematic could not be read. Replace it under **Files**.",
            )
        case SubmissionAttentionReason.SCHEMATIC_PRIMARY_REQUIRED:
            return md_tr(
                t"draft-editor-issue-schematic-primary = You added several schematics. "
                t"Choose the main one under **Files**.",
            )
        case SubmissionAttentionReason.MEDIA_PROCESSING:
            return tr(t"draft-editor-issue-media-processing = Your images or videos are still being processed.")
        case SubmissionAttentionReason.MEDIA_REJECTED:
            return md_tr(
                t"draft-editor-issue-media-rejected = A file could not be used. Replace or remove it under **Files**.",
            )
        case SubmissionAttentionReason.SPONSOR_UNAVAILABLE:
            return tr(
                t"draft-editor-issue-sponsor = The Minecraft server credited for this build is no longer available "
                t"for credit. Turn off server credit to continue."
            )
        case SubmissionAttentionReason.RETRY_EXHAUSTED:
            return md_tr(
                t"draft-editor-issue-retry-exhausted = Creating the build failed several times. "
                t"Try submitting again or ask staff for help if it keeps failing.",
            )
        case SubmissionAttentionReason.PERMISSION_REVOKED:
            return tr(t"draft-editor-issue-permission = You no longer have permission to submit this draft.")
        case _:
            return md_tr(
                t"draft-editor-issue-target-rejected = The build could not be created from these answers. "
                t"Review the answers before resubmitting.",
            )
