"""One open draft, shared by the panel and the messages it opens."""

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from enum import Enum, auto
from functools import partial
from typing import TYPE_CHECKING
from uuid import UUID

import squid_ui as ui
from squid.bot.edit_controller import EditController
from squid.bot.submission import draft_intake
from squid.bot.submission.build_card import CardRenderer
from squid.bot.submission.ui.sections import (
    EditorSection,
    editor_sections,
)
from squid.bot.utils.accounts import get_or_create_discord_account_id
from squid.core.actors import Actor
from squid.core.builds.domain.compatibility import BuildEditions
from squid.core.builds.form import ChoiceOption, FormField, FormManifest, SubmissionOrigin
from squid.core.builds.form.fields import is_empty
from squid.core.builds.form.manifest import SCHEMATIC_RIGHTS_FIELDS
from squid.core.concurrency import run_all, task_group
from squid.core.edits.domain import EditTarget
from squid.core.errors import JSONValue, SquidError
from squid.core.i18n import tr
from squid.core.submissions.application import FinalizationJobSnapshot, StoredDraft
from squid.core.submissions.application.attachment_edits import DRAFT_ATTACHMENTS, AttachmentValues, FileMembership
from squid.core.submissions.application.drafts import DraftRole, draft_actor_id
from squid.core.submissions.application.edits import DRAFT_ANSWERS, answer_values
from squid.core.submissions.application.intake import SuppliedAttachment, classify_supplied_file
from squid.core.submissions.application.schematics import DraftEvidence
from squid.core.submissions.domain import DraftStatus
from squid.core.submissions.domain.finalization import (
    FinalizationJobStatus,
    SubmissionAttentionIssue,
)
from squid.core.submissions.domain.intake import IntakeStatus
from squid.core.submissions.domain.schematics import DraftSchematicState
from squid.core.tags.official import OFFICIAL_TAGS
from squid.runtime import BotApplication
from squid_i18n import Text, md_tr
from squid_reactivity.topics import Topic
from squid_reactivity.transactions import Transaction
from squid_ui.ext.discord import (
    Request,
)

if TYPE_CHECKING:
    from squid.bot.app import RedstoneSquid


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
        render_card: CardRenderer,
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
        self.schematic_added = asyncio.Event()
        """Set when this panel receives a schematic, for SchematicFill to read it."""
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
        return self.projection.latest_value

    @property
    def draft(self) -> StoredDraft:
        return self._current().draft

    @property
    def viewer_account_id(self) -> int:
        return self._current().viewer_account_id

    @property
    def role(self) -> DraftRole:
        return self.draft.role_of(self.viewer_account_id)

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
    def sections(self) -> tuple[EditorSection, ...]:
        """The panel's parts reduced to their visible fields; parts with none are dropped."""
        return editor_sections(self.manifest, self.category, self.fields)

    def section(self, section_id: str) -> EditorSection | None:
        return next((section for section in self.sections if section.id == section_id), None)

    editing_saved_build = False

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

    def missing_required(self) -> tuple[str, ...]:
        """IDs of the required fields without an answer."""
        answers = self.answers
        return tuple(field.id for field in self.fields if field.required and is_empty(answers.get(field.id)))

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
        async with task_group() as tasks:
            listing = tasks.start_soon(application.submission_intake.list, self.draft_id)
            status = tasks.start_soon(application.submission_finalization.status, self.draft_id)
        attachments, result = listing.return_value, status.return_value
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
        forms = (await self.application()).submission_forms
        loaded = await run_all([partial(forms.options, source, self.category, locale=None) for source in sources])
        self.option_sets = {**self.option_sets, **{options.source: options.options for options in loaded}}

    async def save_values(
        self, transaction: Transaction, values: Mapping[str, JSONValue], *, base_revision: int | None = None
    ) -> None:
        """Save several answers as one change; a failure saves none of them and sets the notice."""
        if not values:
            return
        try:
            await self.edits.bind(
                DRAFT_ANSWERS,
                EditTarget.draft(self.draft_id),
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
        self.edits.forget({EditTarget.draft(self.draft_id).identity})
        await self.reload()
        await self.load_options(self.fields)

    async def submit(self) -> None:
        try:
            await (await self.application()).submission_finalization.submit(self.draft_id, locale=None)
        except SquidError as error:
            self.notice = error.public_text()
        else:
            self.notice = ""
            self.edits.forget({EditTarget.draft(self.draft_id).identity})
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
        if any(classify_supplied_file(file.name, file.media_type) == "schematic" for file in files):
            self.schematic_added.set()

    async def remove_file(self, file_id: UUID) -> None:
        self.hallway_report = None
        await self.edits.bind(DRAFT_ATTACHMENTS, EditTarget.draft(self.draft_id), self.draft.snapshot.revision).save(
            AttachmentValues(files=(FileMembership(source_id=file_id, present=False),)).edit_values(),
            tr(t"draft-history-remove-file = Remove submission file"),
        )
        self.notice = ""

    async def use_file(self, file_id: UUID) -> None:
        """Download a file found in the build-log post the draft was inferred from."""
        try:
            await draft_intake.receive_retained_file(await self.application(), self.draft_id, file_id)
        except Exception:
            self.notice = tr(
                t"draft-editor-file-download-failed = The file could not be downloaded. Replace or remove it."
            )
        else:
            self.notice = ""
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
                    t"draft-inference-review = Filled empty answers from your schematic. "
                    t"Review them, and check that the schematic includes the whole build."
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
                    combinations = sorted(
                        {
                            tuple(sorted(OFFICIAL_TAGS.without_implied(match.pattern_keys, "door")))
                            for match in hall.patterns
                        }
                    )
                    arrangements = " / ".join(
                        " + ".join(tag.label for key in keys if (tag := OFFICIAL_TAGS.get(key)))
                        for keys in combinations
                        if keys
                    )
                    seal = {
                        "sealed": tr(t"draft-hallway-sealed = Sealed"),
                        "passage_remains": tr(t"draft-hallway-passage = An air path remains"),
                        "unknown": tr(t"draft-hallway-seal-unknown = Seal uncertain"),
                    }[hall.seal]
                    if not hall.framed:
                        seal = tr(t"draft-hallway-frameless = No frame found, so check this size and enter it yourself")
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
        await self.edits.bind(DRAFT_ATTACHMENTS, EditTarget.draft(self.draft_id), self.draft.snapshot.revision).save(
            AttachmentValues(primary=file_id, select_primary=True).edit_values(),
            tr(t"draft-history-primary = Choose primary schematic"),
        )
        self.notice = ""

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
