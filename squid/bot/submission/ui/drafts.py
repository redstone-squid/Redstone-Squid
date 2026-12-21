"""The private Discord panel for filling in and submitting a build draft.

A submission draft stores answers keyed by the field IDs of a pinned FormManifest. The
manifest groups fields into sections such as "Name and creators" or "Door size and door type".
The draft panel (DraftEditorScreen) is one message: a row per section listing every answer
in it with an Edit button beside the row, a Files row, and the Submit button.

Editing never replaces that overview:

- A section whose fields all fit a Discord modal (at most five typed fields) opens the
  modal directly.
- Other sections open a separate private message (SectionEditorScreen), with paged
  selects for catalogue fields such as patterns, or a button such as Measure volume.
- Files open in their own message too (FilesEditorScreen), and Preview opens a message
  showing the build card other people will see and the records it would take
  (BuildPreviewScreen).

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
from collections.abc import Awaitable, Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass
from enum import Enum, auto
from functools import partial
from typing import TYPE_CHECKING, Any, Literal, Self, cast, override
from uuid import UUID

import squid_ui as ui
import squid_ui.ext.discord as sd
from squid.bot.accounts.identity import ensure_account
from squid.bot.chrome import CHROME
from squid.bot.edit_controller import EditController
from squid.bot.frame import Confirmation, ScreenFrame
from squid.bot.routes import AppRequest, AppRoutes, ScreenUnavailable
from squid.bot.submission import draft, draft_intake
from squid.bot.submission.build_card import BuildCard, CardRenderer
from squid.bot.submission.ui import controls as build_controls
from squid.bot.submission.ui.draft_tools import DraftSchematics
from squid.bot.submission.ui.editor import BuildEditorScreen, EditorSection
from squid.bot.submission.ui.impact import ImpactScreen, RecordImpact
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
from squid.core.builds.form.manifest import SCHEMATIC_RIGHTS_FIELDS
from squid.core.errors import AuthorizationError, JSONValue, SquidError
from squid.core.i18n import tr
from squid.core.records.application.preview import RecordPreview
from squid.core.records.domain.models import BuildKind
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
from squid_ui.ext.discord import (
    PressEvent,
    Request,
    ResponseSpec,
    Screen,
    ScreenNode,
    ScreenResultEvent,
    SessionKey,
    SessionSpec,
)
from squid_ui.ext.discord.modal import FileField
from squid_ui.ext.discord.target_types import ComponentsV2Target

if TYPE_CHECKING:
    from squid.bot.app import RedstoneSquid

router = AppRoutes()


MAX_FILES_PER_UPLOAD = 4
"""Files accepted by one Add files modal, matching the four file options of /submit."""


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


class DraftWorkspace(ui.Reactive):
    """One open draft, shared by the panel and the editor and preview messages it opens.

    The workspace loads the draft, its files, and its finalization result, and reloads them
    when the draft's topic publishes a change, for example when a background worker finishes
    the build. Every message that reads it redraws after a save, whichever message made it.
    Reads and actions resolve a current Actor so staff authority and account changes survive
    every service call. An account ID alone cannot carry Discord roles or bot ownership.
    """

    notice: ui.TextLike = ui.state("")
    """An error from the last action, shown until the next action replaces it."""
    hallway_report: ui.assets.Asset | None = ui.state(None, opaque=True)
    """Block coordinates for the inference result in the current notice."""
    option_sets: Mapping[str, tuple[ChoiceOption, ...]] = ui.state({})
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

    @ui.resource(pending=ui.resources.PendingMode.ATOMIC)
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
        raise ui.resources.ResourceNotReadyError(message)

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
    def evidence(self) -> DraftEvidence | None:
        return self._current().evidence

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
        """Fields visible for the current answers, files and draft origin, in manifest order."""
        answers = self.answers
        shares = self.draft.has_schematic or any(item.kind == "schematic" for item in self.attachments)
        return tuple(
            field
            for field in self.manifest.fields_for(self.category)
            if field.id != "ai_generated"
            and field.is_visible(answers, self.draft.origin)
            and (shares or field.id not in SCHEMATIC_RIGHTS_FIELDS)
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

    def history_actions(self) -> tuple[ui.semantic.Action[Request], ...]:
        return self.edits.actions()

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

    async def change_category(self, category: str) -> None:
        """Move the draft to another category; edits made before it can no longer be undone."""
        try:
            await (await self.application()).submission_drafts.change_category(
                self.draft_id, category, base_revision=self.draft.snapshot.revision
            )
        except SquidError as error:
            self.notice = error.public_text()
            return
        self.notice = ""
        self.hallway_report = None
        self.edits.forget({draft_target(self.draft_id).identity})
        await self.reload()
        await self.load_options(self.fields)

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

    async def add_files(self, files: Sequence[ui.forms.UploadedFile], *, base_revision: int | None = None) -> None:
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
                self.hallway_report = ui.file(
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
        self, file_id: UUID, source: ui.forms.UploadedFile, *, base_revision: int | None = None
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


class DraftRecoveryScreen(Screen[None, Any, "RedstoneSquid"]):
    """Offer recovery without loading the form or its attachments."""

    policy = ResponseSpec(audience="personal")
    mode: Literal["retry", "help", "done"] = ui.state("retry")
    notice: ui.TextLike | None = ui.state(None)

    def __init__(self, draft_id: UUID, draft: StoredDraft | None, account_id: int, *, delete: bool = False) -> None:
        self.draft_id = draft_id
        self.name = str(draft.snapshot.answers.get("display_name") or draft_id) if draft else str(draft_id)
        self.can_delete = draft is not None and draft.viewer(account_id).can_discard
        self.edit = draft is not None and draft.edit_source is not None
        self.confirmation = Confirmation()
        if delete and self.can_delete:
            self._ask_delete()

    @router.route("/drafts/{draft_id}/recovery")
    @classmethod
    async def open(
        cls, request: AppRequest, draft_id: UUID, mode: Literal["retry", "help", "delete"] = "retry"
    ) -> Self:
        await ensure_account(request)
        screen = await cls.load(request, draft_id, delete=mode == "delete")
        if mode == "help":
            screen.mode = "help"
        return screen

    @classmethod
    async def load(cls, request: AppRequest, draft_id: UUID, *, delete: bool = False) -> Self:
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
        return cls(draft_id, draft, draft_actor_id(actor), delete=delete)

    @override
    def render(self) -> ScreenFrame[AppRequest]:
        name, identifier = self.name, str(self.draft_id)
        # The list also links back into this editor.
        from squid.bot.submission.ui.saved_drafts import SavedDraftsScreen

        drafts = ui.routed_action(
            tr(t"draft-recovery-list = My drafts"), SavedDraftsScreen.open_drafts.custom_id(), key="drafts"
        )
        if self.mode == "done":
            return ScreenFrame(body=ui.status(tr(t"draft-recovery-deleted = Draft deleted.")), actions=(drafts,))
        if self.mode == "help":
            return ScreenFrame(
                body=ui.paragraph(
                    md_tr(t"draft-recovery-request = I need help with {name} on Discord. Draft ID: {identifier}")
                ),
                actions=(
                    ui.link(
                        tr(t"draft-recovery-community = Open community Discord"),
                        "https://discord.gg/redstone",
                        key="community",
                    ),
                    drafts,
                ),
            )
        return ScreenFrame(
            body=(
                ui.paragraph(md_tr(t"draft-recovery-failed = Could not open {name}.")),
                self.notice is not None and ui.status(self.notice, tone=ui.Tone.DANGER),
            ),
            interrupt=self.confirmation.pending,
            actions=(
                ui.routed_action(
                    tr(t"draft-recovery-retry = Try again"),
                    DraftEditorScreen.open_draft.custom_id(draft_id=self.draft_id),
                    key="retry",
                ),
                ui.action(tr(t"draft-recovery-help = Get help"), self._help, key="help"),
                self.can_delete and ui.action(tr(t"draft-recovery-delete = Delete draft"), self._confirm, key="delete"),
                drafts,
            ),
        )

    async def _help(self, event: PressEvent[RedstoneSquid]) -> None:
        self.mode = "help"

    async def _confirm(self, event: PressEvent[RedstoneSquid]) -> None:
        self._ask_delete()

    def _ask_delete(self) -> None:
        name = self.name
        self.confirmation.ask(
            tr(t"draft-recovery-delete = Delete draft"),
            (
                ui.paragraph(md_tr(t"draft-recovery-confirm = Permanently delete the answers and files in {name}?")),
                self.edit
                and ui.paragraph(tr(t"draft-recovery-published = Your published build will stay in the catalogue.")),
            ),
            confirm=tr(t"draft-recovery-delete = Delete draft"),
            note=tr(t"draft-recovery-final = This cannot be undone."),
            on_confirm=self._delete,
        )

    async def _delete(self, event: ui.ActionEvent[AppRequest]) -> None:
        await event.acknowledge()
        actor = await event.context.client.actors.resolve(event.context, refresh=True)
        self.notice = None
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
    policy = ResponseSpec(
        audience="personal",
        timeout=600,
        live_updates=True,
        retain_routed_on_timeout=True,
        session=SessionSpec("draft"),
    )

    def __init__(self, workspace: DraftWorkspace) -> None:
        self.session_id: UUID | None = None
        super().__init__(workspace)
        self.contribute(draft.checks, self._date_checks)
        self.contribute(draft.checks, self._door_checks)
        self.install(partial(DraftSchematics, workspace))

    @property
    @override
    def addition_target(self) -> TextLike:
        name = self.workspace.answers.get("display_name")
        if isinstance(name, str) and name.strip():
            return tr(t"draft-add-target = Draft {name}")
        return tr(t"draft-add-target-untitled = Your build draft")

    @classmethod
    async def load(
        cls,
        client: RedstoneSquid,
        draft_id: UUID,
        *,
        changes: Topic,
        render_card: CardRenderer | None = None,
        resolve_actor: Callable[[], Awaitable[Actor]],
        notice: ui.TextLike = "",
    ) -> Self:
        """Open the saved answers in the current editor.

        Catalogue options are loaded up front so the summary can show their labels.

        Args:
            render_card: Draws the build card for Preview; without it the panel has no Preview button.
            notice: Text shown at the top of the panel until the submitter's next action, such as
                command options that could not be used.

        Raises:
            ValueError: The draft is on a form revision this server does not serve, as during a deploy.
        """
        actor = await resolve_actor()
        application = client.application_for(actor)
        draft = await application.submission_drafts.get_accessible(draft_id)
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
            return await DraftRecoveryScreen.load(request, draft_id)
        screen.session_id = session
        key = (request.user.id, str(draft_id))
        screen.session_key = SessionKey.custom("draft", key if session is None else (*key, str(session)))
        return screen

    @override
    def render(self) -> tuple[ScreenNode, ...]:
        ws = self.workspace
        if self.expired or not ws.loaded:
            message = (
                tr(t"draft-editor-expired = This panel has closed. Your answers are saved.")
                if self.expired
                else tr(t"draft-editor-load-failed = Could not load your draft.")
            )
            return (
                ui.status(message),
                ui.actions(
                    ui.routed_action(
                        tr(t"draft-editor-reopen = Reopen draft"),
                        DraftEditorScreen.open_draft.custom_id(draft_id=ws.draft_id, session=self.session_id),
                        key="reopen",
                    ),
                    key="draft-reopen",
                    overflow="menu",
                ),
            )
        phase = ws.phase
        children: list[Any] = [_header(ws, phase, self.mention)]
        if phase in EDITABLE_PHASES:
            children.append(ui.note(self._tips()))
        children.append(ui.divider().keep_with_next())
        children.extend(self._overview(phase) if phase in EDITABLE_PHASES else self._summary(phase))
        accent = {
            Phase.EDITING: ui.AccentRole.BRAND,
            Phase.WAITING_FOR_FILES: ui.AccentRole.BRAND,
            Phase.NEEDS_CHANGES: ui.Tone.WARNING,
            Phase.CREATING: ui.AccentRole.BRAND,
            Phase.DONE: ui.Tone.SUCCESS,
            Phase.EXPIRED: ui.Tone.DANGER,
        }[phase]
        history = ws.edits.controls() if phase in EDITABLE_PHASES else ws.edits.refresh_controls()
        return (ui.section(*children, accent=accent), *history)

    def _tips(self) -> Text:
        """How the draft is kept, and the /add shortcut."""
        ws = self.workspace
        if ws.phase is Phase.EDITING and ws.draft.expires_at is not None:
            account = self.mention("account")
            expires = ws.draft.expires_at.to_stdlib()
            kept = md_tr(
                t"draft-editor-kept-until-account = Saved as you go. Reopen it from {account} until {expires}."
            )
        else:
            kept = tr(t"draft-editor-kept = Saved as you go.")
        hint = self.add_hint()
        return kept if hint is None else Text.join(" ", (kept, hint))

    def _date_checks(self) -> Iterator[TextLike]:
        answers = self.workspace.answers
        if answers.get("completion_date") and not answers.get("completion_evidence"):
            yield tr(t"draft-check-date = Add a source for the completion date.")

    def _door_checks(self) -> Iterator[TextLike]:
        """Flag a size entered too roughly to rank for smallest records."""
        answers = self.workspace.answers
        if self.workspace.category != "door" or answers.get("door_expansion"):
            return
        dimensions = [answers.get(field) for field in ("capture_width", "capture_height", "capture_depth")]
        if dimensions == [None, None, None]:
            return
        if (answers.get("dimensions_approximate") or None in dimensions) and (
            not answers.get("reported_volume") or answers.get("reported_volume_approximate")
        ):
            yield tr(t"draft-check-volume = Smallest records need an exact size or volume.")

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
            ui.cluster(
                ui.paragraph(file_summary).truncate(),
                ui.action_row(
                    ui.action(tr(t"draft-editor-edit = Edit"), self._open_files, key="edit_files")
                    if ws.attachments
                    else ui.action(tr(t"draft-editor-add-files = Add files"), self._add_files, key="add_files")
                ),
                key="draft-files",
            ).unbreakable()
        ]
        for tools in ui.use(draft.file_tools):
            files.extend(tools())
        children: list[Any] = [
            ui.paginated(*sections, ui.stack(*files).unbreakable(), key="draft-sections", title=""),
        ]
        preview = ws.render_card is not None and ui.action(
            tr(t"draft-editor-preview = Preview"), sd.on_press(self._preview), key="preview"
        )
        site_url = ws.client.notification_site_url
        web_link = site_url is not None and ui.link(
            tr(t"draft-editor-web = Continue draft on web"),
            f"{site_url}/drafts/{ws.draft.snapshot.id}",
            key="continue-web",
        )
        if phase is Phase.WAITING_FOR_FILES:
            children.extend(
                (
                    ui.paragraph(tr(t"draft-editor-waiting-hint = This message updates when your files are ready.")),
                    ui.actions(
                        preview,
                        ui.action(tr(t"draft-editor-refresh = Refresh"), sd.on_press(self._refresh), key="refresh"),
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
            footer = tr(
                t"""
                draft-editor-required-empty = {{ {NUMBER(count)} ->
                    [one] One required field is empty.
                   *[other] {NUMBER(count)} required fields are empty.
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
        checks = [line for check in ui.use(draft.checks) for line in check()]
        children.extend(
            (
                ui.paragraph(Text.join("\n", (*checks, footer))),
                ui.actions(
                    not owner_submits
                    and ui.action(
                        tr(t"draft-editor-submit = Submit draft"),
                        sd.on_press(self._submit),
                        key="submit",
                        tone=ui.Tone.SUCCESS,
                        available=not missing,
                    ),
                    preview,
                    ws.draft.edit_source is None
                    and ws.draft.predecessor_id is None
                    and ui.action(
                        tr(t"draft-editor-category = Change build kind"),
                        sd.on_press(self._open_category),
                        key="category",
                    ),
                    ws.draft.edit_source is None
                    and ui.action(
                        tr(t"draft-editor-editors = Editors"), sd.on_press(self._open_editors), key="editors"
                    ),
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
        children: list[Any] = [ui.paragraph(answers.text(section)).truncate() for section in ws.sections]
        children.append(ui.paragraph(_files_text(ws)).truncate())
        if phase is Phase.CREATING:
            children.extend(
                (
                    ui.divider().keep_with_next(),
                    ui.actions(
                        ui.action(tr(t"draft-editor-refresh = Refresh"), self._refresh, key="refresh"),
                        key="draft-creating-actions",
                        overflow="menu",
                    ),
                )
            )
        elif phase is Phase.DONE and ws.result is not None and ws.result.result is not None:
            children.extend(
                (
                    ui.divider().keep_with_next(),
                    ui.actions(
                        ui.routed_action(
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

    async def _open_files(self, event: PressEvent) -> None:
        await self.open_tool(event, FilesEditorScreen(self.workspace))

    async def _add_files(self, event: PressEvent) -> None:
        await present_add_files(self.workspace, event)

    async def _record_preview(self) -> RecordPreview:
        ws = self.workspace
        return await (await ws.application()).record_previews.draft(ws.draft.snapshot.id)

    async def _preview(self, event: PressEvent) -> None:
        await self.open_tool(event, BuildPreviewScreen(self.workspace, self._record_preview))

    async def _open_editors(self, event: PressEvent) -> None:
        screen = DraftEditorsScreen(self.workspace)
        await screen.load_names()
        await self.open_tool(event, screen)

    async def _open_category(self, event: PressEvent) -> None:
        await self.open_tool(event, DraftCategoryScreen(self.workspace))

    async def _refresh(self, event: PressEvent) -> None:
        await self.workspace.reload()

    async def _submit(self, event: PressEvent) -> None:
        await event.acknowledge()
        await self.workspace.submit()


class FilesEditorScreen(Screen[None]):
    """A private message for adding, replacing, and removing the draft's files."""

    policy = ResponseSpec(audience="personal", timeout=600, live_updates=True, session=DETAIL_SESSION)
    selected_file: str | None = ui.state(None)

    def __init__(self, workspace: DraftWorkspace) -> None:
        self.session_id: UUID | None = None
        self.workspace = workspace

    @override
    def render(self) -> tuple[ScreenNode, ...]:
        ws = self.workspace
        if (closed := closed_detail(self, ws)) is not None:
            return closed
        files = ws.attachments
        selected = next((item for item in files if str(item.id) == self.selected_file), None)
        children: list[Any] = [ui.heading(tr(t"draft-editor-files-heading = Files"))]
        if ws.notice:
            children.append(ui.status(ws.notice, tone=ui.Tone.WARNING))
        schematic_count = sum(item.kind == "schematic" for item in files)
        if schematic_count > 1:
            children.append(
                ui.paragraph(
                    tr(
                        t"draft-editor-main-schematic-help = Choose which schematic to use for this build's preview and schematic tools. Select that file below, then choose Use as main schematic."
                    )
                )
            )
        if files:
            pages: list[ScreenNode] = []
            for start in range(0, len(files), 5):
                shown = files[start : start + 5]
                active = selected if selected in shown else None
                content: list[ScreenNode] = [
                    ui.paragraph(_files_text(ws, files=shown, heading=False)),
                    ui.choices(
                        *(ui.choice(item.filename[:100], key=str(item.id)) for item in shown),
                        on_change=self._select_file,
                        selection=(str(active.id),) if active is not None else (),
                        key=f"file-{start}",
                        placeholder=tr(t"draft-editor-choose-file = Choose a file to manage…"),
                    ),
                ]
                if active is not None:
                    content.append(self._file_actions(active, schematic_count))
                pages.append(ui.stack(*content).unbreakable())
            children.append(ui.paginated(*pages, key="files", page_size=1))
        else:
            children.append(ui.paragraph(_files_text(ws, heading=False)))
        children.extend(
            (
                ui.divider().keep_with_next(),
                done_row(
                    self._done,
                    ui.action(tr(t"draft-editor-add-files = Add files"), self._add_files, key="add_files"),
                    *ws.history_actions(),
                ),
            )
        )
        return (ui.section(*children, accent=ui.AccentRole.BRAND),)

    def _file_actions(self, selected: SuppliedAttachment, schematic_count: int) -> ScreenNode:
        return ui.actions(
            selected.source is not None
            and selected.status is IntakeStatus.PENDING
            and ui.action(tr(t"draft-editor-use-file = Use this file"), self._use_file, key="use_file"),
            ui.action(tr(t"draft-editor-replace-file = Replace"), self._replace_file, key="replace_file"),
            ui.action(
                tr(t"draft-editor-remove-file = Remove"),
                self._remove_file,
                key="remove_file",
                tone=ui.Tone.DANGER,
            ),
            selected.kind == "schematic"
            and selected.status is IntakeStatus.READY
            and schematic_count > 1
            and ui.action(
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

    async def _select_file(self, event: ui.ChoiceEvent) -> None:
        self.selected_file = event.selected[0] if event.selected else None

    async def _add_files(self, event: PressEvent) -> None:
        await present_add_files(self.workspace, event)

    async def _remove_file(self, event: PressEvent) -> None:
        if (file_id := self._selected_id()) is not None:
            await self.workspace.remove_file(file_id)
            self.selected_file = None

    async def _use_file(self, event: PressEvent) -> None:
        if (file_id := self._selected_id()) is not None:
            await event.acknowledge()
            await self.workspace.use_file(file_id)

    async def _make_main_schematic(self, event: PressEvent) -> None:
        if (file_id := self._selected_id()) is not None:
            await self.workspace.make_main_schematic(file_id)

    async def _replace_file(self, event: PressEvent) -> None:
        file_id = self._selected_id()
        if file_id is None:
            return

        revision = self.workspace.draft.snapshot.revision

        async def supplied(event: ui.SubmitEvent) -> None:
            source = event.values.get("file")
            if isinstance(source, ui.forms.UploadedFile):
                new_id = await self.workspace.replace_file(file_id, source, base_revision=revision)
                if new_id is not None:
                    self.selected_file = str(new_id)

        await event.present_form(
            ui.forms.FormSpec[Request[Any, Any]](
                tr(t"draft-editor-replace-title = Replace file"),
                (FileField(key="file", label=tr(t"draft-editor-replacement-label = New file"), minimum=1, maximum=1),),
            ),
            key="replace-file",
            on_submit=supplied,
        )

    async def _done(self, event: PressEvent) -> None:
        self.complete(event, None)


class DraftCategoryScreen(Screen[None]):
    """A private message for moving the draft to another category, which names the answers that would go."""

    policy = ResponseSpec(audience="personal", timeout=600, live_updates=True, session=DETAIL_SESSION)
    chosen: str | None = ui.state(None)

    def __init__(self, workspace: DraftWorkspace) -> None:
        self.session_id: UUID | None = None
        self.workspace = workspace

    @override
    def render(self) -> tuple[ScreenNode, ...]:
        ws = self.workspace
        if (closed := closed_detail(self, ws)) is not None:
            return closed
        target = self.chosen if self.chosen != ws.category else None
        children: list[Any] = [ui.heading(tr(t"draft-category-heading = Build kind"))]
        if ws.notice:
            children.append(ui.status(ws.notice, tone=ui.Tone.WARNING))
        children.append(
            ui.choices(
                *(ui.choice(category.label, key=category.code) for category in ws.manifest.categories),
                on_change=self._choose,
                selection=(target or ws.category,),
                key="category",
            )
        )
        if target is not None:
            stored = ws.stored_answers
            kept = ws.manifest.carried_answers(target, stored, origin=ws.origin)
            # A measurement's "approximate" mark goes with the measurement, so it isn't named.
            marks = {field.approximate_field for field in ws.manifest.fields_for(ws.category)}
            dropped = [key for key in stored if key not in kept and key not in marks and not is_empty(stored[key])]
            if dropped:
                lost = field_names(ws.manifest, ws.category, dropped)
                children.append(ui.paragraph(tr(t"draft-category-lost = These answers will be deleted: {lost}.")))
        children.extend(
            (
                ui.divider().keep_with_next(),
                done_row(self._done)
                if target is None
                else ui.actions(
                    ui.action(
                        tr(t"draft-category-confirm = Change build kind"),
                        self._change,
                        key="change",
                        emphasis=ui.semantic.Emphasis.STRONG,
                    ),
                    ui.action(tr(t"draft-category-cancel = Cancel"), self._done, key="cancel"),
                    key="change-row",
                    overflow="menu",
                ),
            )
        )
        return (ui.section(*children, accent=ui.AccentRole.BRAND),)

    async def _choose(self, event: ui.ChoiceEvent) -> None:
        self.chosen = event.selected[0]

    async def _change(self, event: PressEvent) -> None:
        if self.chosen is None:
            return
        await self.workspace.change_category(self.chosen)
        if not self.workspace.notice:
            self.complete(event, None)

    async def _done(self, event: PressEvent) -> None:
        self.complete(event, None)


class DraftEditorsScreen(Screen[None]):
    """A private message listing who can edit the draft, where the owner invites and removes editors."""

    policy = ResponseSpec(audience="personal", timeout=600, live_updates=True, session=DETAIL_SESSION)
    names: Mapping[int, TextLike] = ui.state({})
    left: bool = ui.state(False)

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
            names[account_id] = ui.mention(int(discord[0].subject)) if discord else (shown or "?")
        self.names = names

    @override
    def render(self) -> tuple[ScreenNode, ...]:
        ws = self.workspace
        if self.left:
            return (ui.status(tr(t"draft-editors-left = You left this draft. You can dismiss this message.")),)
        if (closed := closed_detail(self, ws)) is not None:
            return closed
        draft = ws.draft
        manages = ws.role is not DraftRole.EDITOR
        owner = self.names.get(draft.snapshot.owner_account_id, "?")
        children: list[Any] = [
            ui.heading(tr(t"draft-editors-heading = Editors")),
            ui.paragraph(
                md_tr(
                    t"draft-editors-help = Editors can change answers and files. Only the owner, {owner}, "
                    t"can submit or discard the draft. Editors lose access once it is submitted."
                )
            ),
        ]
        if ws.notice:
            children.append(ui.status(ws.notice, tone=ui.Tone.WARNING))
        editors = sorted(draft.editor_account_ids)
        if not editors:
            children.append(ui.paragraph(tr(t"draft-editors-none = Nobody else can edit this draft yet.")))
        for account_id in editors:
            name = self.names.get(account_id, "?")
            children.append(
                ui.cluster(
                    ui.paragraph(name),
                    ui.action_row(
                        ui.action(
                            tr(t"draft-editors-remove = Remove"),
                            partial(self._remove, account_id),
                            key=f"remove-{account_id}",
                        )
                    ),
                ).unbreakable()
                if manages
                else ui.paragraph(name)
            )
        if manages and len(editors) < MAX_DRAFT_EDITORS:
            children.append(
                ui.entity_picker(
                    key="draft-editor-invite",
                    entity_type=ui.entity.EntityType.USER,
                    on_change=self._invite,
                    placeholder=tr(t"draft-editors-invite = Invite a Discord user to edit…"),
                )
            )
        children.extend(
            (
                ui.divider().keep_with_next(),
                done_row(
                    self._done,
                    not manages
                    and ui.action(
                        tr(t"draft-editors-leave = Leave draft"), self._leave, key="leave", tone=ui.Tone.DANGER
                    ),
                ),
            )
        )
        return (ui.section(*children, accent=ui.AccentRole.BRAND),)

    async def _invite(self, event: ui.EntityEvent[Request]) -> None:
        target = event.selected[0]
        if isinstance(target.id, int):
            await self.workspace.add_editor(target.id)
            await self.load_names()

    async def _remove(self, account_id: int, event: PressEvent) -> None:
        await self.workspace.remove_editor(account_id)

    async def _leave(self, event: PressEvent) -> None:
        await self.workspace.remove_editor(self.workspace._current().viewer_account_id)
        self.left = not self.workspace.notice

    async def _done(self, event: PressEvent) -> None:
        self.complete(event, None)


class BuildPreviewScreen(Screen[None]):
    """A private message showing the card other people will see once the draft is submitted.

    The card is drawn by the same renderer as posted builds, from preview_build, and redraws
    whenever the draft changes. Images and schematics are not shown: they attach to the build
    only when it is created. Build kinds with records end with the draft's record impact.
    """

    policy = ResponseSpec(
        audience="personal", timeout=600, live_updates=True, session=SessionSpec("draft-preview"), max_messages=2
    )

    def __init__(self, workspace: DraftWorkspace, records: Callable[[], Awaitable[RecordPreview]]) -> None:
        self.session_id: UUID | None = None
        self.workspace = workspace
        self.impact = RecordImpact(records, self._open_details) if workspace.category in BuildKind else None

    @ui.resource
    async def card(self) -> ScreenNode | None:
        """Render a draft card when the host provides a renderer."""
        ws = self.workspace
        if ws.render_card is None:
            return None
        answers = ws.manifest.visible_answers(ws.category, ws.draft.snapshot.answers, origin=ws.draft.origin)
        definitions = {
            definition.stable_key: definition for definition in await (await ws.application()).tags.public_definitions()
        }
        build = preview_build(ws.category, answers, definitions, ai_generated=ws.draft.ingested)
        build.predecessor_id = ws.draft.predecessor_id
        build.iteration_note = ws.draft.iteration_note
        return ws.render_card(build.copy_for_edit(source_messages=ws.draft.source_messages))

    @override
    def render(self) -> ui.DocumentLike[ComponentsV2Target, Any]:
        intro = ui.paragraph(
            md_tr(
                t"draft-editor-preview-intro = **Preview** · This is the card others will see once you submit. "
                t"It updates as you edit; images and schematics appear after submission.",
            )
        )
        return (intro, *self._card(), self.impact)

    def _card(self) -> tuple[ScreenNode, ...]:
        latest = self.card.latest_ready
        if isinstance(self.card.status, ui.resources.Failed):
            if latest is not None and latest.value is not None:
                return (
                    ui.note(
                        tr(t"draft-editor-preview-stale = Could not refresh the preview. Showing the previous card.")
                    ),
                    latest.value,
                )
            return (ui.paragraph(tr(t"draft-editor-preview-failed = The preview could not be drawn.")),)
        if latest is None:
            return (ui.status(tr(t"draft-editor-preview-loading = Drawing the preview…")),)
        if latest.value is None:
            return (ui.note(tr(t"draft-editor-preview-empty = No preview is available yet.")),)
        return (latest.value,)

    async def _open_details(self, event: PressEvent, details: ImpactScreen) -> None:
        await self.open_child(event, details, on_result=self._details_closed)

    async def _details_closed(self, event: ScreenResultEvent[None]) -> None:
        """The comparison is read-only."""


# Text shared by the panel and its editor messages


_WORKING = ui.Role("draft.working", base=ui.Tone.INFO, marker="⏳ ")


def _header(ws: DraftWorkspace, phase: Phase, mention: Callable[[str], Text]) -> Any:
    """Title, a sentence about the current phase unless still editing, and any problems to fix."""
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
    status: TextLike | None
    match phase:
        case Phase.EDITING:
            status = None
        case Phase.WAITING_FOR_FILES:
            status = md_tr(
                t"draft-editor-status-waiting = **Submitted. Waiting for your files to finish processing.** "
                t"The submission continues on its own once they are ready. "
                t"Editing answers or files will require resubmission.",
            )
        case Phase.NEEDS_CHANGES:
            status = md_tr(
                t"draft-editor-status-needs-changes = **Your draft needs changes.** "
                t"Review the problems below before resubmitting.",
            )
        case Phase.CREATING:
            status = tr(
                t"draft-editor-status-creating = Creating your build. "
                t"This usually takes under a minute; this message updates when it is done."
            )
        case Phase.DONE:
            result = ws.result.result if ws.result is not None else None
            status = (
                md_tr(
                    t"draft-editor-status-done = Your build was saved as **#{(build_id := result.build_id)!s}** "  # noqa: F841 - captured text identifier
                    t"and is now pending review. You can still edit it while it waits.",
                )
                if result is not None
                else tr(t"draft-editor-status-done-unknown = Your build was saved and is now pending review.")
            )
        case Phase.EXPIRED:
            submit = mention("submit")
            status = md_tr(
                t"draft-editor-status-expired = This draft expired before it was submitted. "
                t"Start a new one with {submit}; your answers are listed below for reference.",
            )
    marker = {
        Phase.WAITING_FOR_FILES: _WORKING.status_marker,
        Phase.CREATING: _WORKING.status_marker,
        Phase.NEEDS_CHANGES: ui.Tone.WARNING.status_marker,
        Phase.DONE: ui.Tone.SUCCESS.status_marker,
    }.get(phase, "")
    lines: list[TextLike] = [title]
    if status is not None:
        lines.append(Text(t"{marker}{status}"))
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
        lines.append(Text(t"{ui.Tone.WARNING.status_marker}{ws.notice}"))
    return ui.paragraph(Text.join("\n", lines)).truncate()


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
                status = tr(t"draft-editor-file-failed = Upload failed. Replace or remove it.")
            case IntakeStatus.FAILED:
                status = tr(t"draft-editor-file-failed-final = Upload failed")
            case _ if item.source is not None and editable:
                status = tr(t"draft-editor-file-not-added = Not added yet. Choose it under Edit to use it.")
            case _ if item.source is not None:
                status = tr(t"draft-editor-file-not-used = Not used")
            case _:
                status = tr(t"draft-editor-file-uploading = Uploading…")
        # Escaped text, not a code span: Discord shows escape backslashes inside code spans literally.
        parts: list[TextLike] = [md(t"**{item.filename}**"), kind]
        if status is not None:
            marker = ui.Tone.WARNING.status_marker if item.status is IntakeStatus.FAILED else ""
            parts.append(Text(t"{marker}{status}"))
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


async def present_add_files(ws: DraftWorkspace, event: PressEvent) -> None:
    """Show a modal accepting up to MAX_FILES_PER_UPLOAD files and attach them to the draft."""

    revision = ws.draft.snapshot.revision

    async def supplied(event: ui.SubmitEvent) -> None:
        uploaded = event.values.get("files")
        files = uploaded if isinstance(uploaded, tuple) else (uploaded,) if uploaded is not None else ()
        await ws.add_files(
            tuple(item for item in files if isinstance(item, ui.forms.UploadedFile)), base_revision=revision
        )

    await event.present_form(
        ui.forms.FormSpec[Request[Any, Any]](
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
