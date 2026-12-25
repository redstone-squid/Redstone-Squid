"""The draft's main message: its card, its records, what is missing, and Submit."""

import logging
from collections.abc import Awaitable, Callable, Iterator, Mapping
from functools import partial
from typing import TYPE_CHECKING, Any, Self, override
from uuid import UUID

import squid_ui as ui
import squid_ui.ext.discord as sd
from squid.bot.accounts.identity import ensure_account
from squid.bot.chrome import CHROME
from squid.bot.routes import AppRequest, AppRoutes, ScreenUnavailable
from squid.bot.submission import draft
from squid.bot.submission.build_card import BuildCard, CardRenderer
from squid.bot.submission.ui import controls as build_controls
from squid.bot.submission.ui.drafts.category import DraftCategoryScreen
from squid.bot.submission.ui.drafts.editors import DraftEditorsScreen
from squid.bot.submission.ui.drafts.files import FilesEditorScreen, files_text, present_add_files
from squid.bot.submission.ui.drafts.recovery import DraftRecoveryScreen
from squid.bot.submission.ui.drafts.schematics import DraftSchematics, SchematicFill
from squid.bot.submission.ui.drafts.workspace import EDITABLE_PHASES, DraftWorkspace, Phase
from squid.bot.submission.ui.editor import BuildEditorScreen
from squid.bot.submission.ui.impact import RecordImpact
from squid.bot.submission.ui.live_card import LiveCard
from squid.bot.submission.ui.sections import (
    FILES_SECTION,
    SectionAnswers,
    field_names,
    problem_text,
)
from squid.core.actors import Actor
from squid.core.errors import AuthorizationError
from squid.core.i18n import tr
from squid.core.records.application.preview import RecordPreview
from squid.core.records.domain.models import BuildKind
from squid.core.submissions.application.build_target import preview_build
from squid.core.submissions.application.drafts import DraftRole, draft_actor_id
from squid.core.submissions.domain.finalization import (
    SubmissionAttentionIssue,
    SubmissionAttentionReason,
)
from squid.core.submissions.errors import DraftAccessDeniedError, DraftNotFoundError
from squid.core.versions.domain import MinecraftVersion, ReleaseCatalogue
from squid_i18n import Text, md_tr
from squid_reactivity.topics import Topic
from squid_ui.content.text import TextLike
from squid_ui.ext.discord import (
    PressEvent,
    ResponseSpec,
    ScreenNode,
    SessionKey,
    SessionSpec,
)
from squid_ui.ext.discord.target_types import ComponentsV2Target

if TYPE_CHECKING:
    from squid.bot.app import RedstoneSquid

router = AppRoutes()


_PROCESSING_REASONS = frozenset(
    {SubmissionAttentionReason.SCHEMATIC_PROCESSING, SubmissionAttentionReason.MEDIA_PROCESSING}
)


_WORKING = ui.Role("draft.working", base=ui.Tone.INFO, marker="⏳ ")


class DraftEditorScreen(BuildEditorScreen[None, DraftWorkspace]):
    """The draft panel: the build card and its records, then what is missing and Submit.

    After submission it shows progress and a read-only summary, ending with a link to edit the
    created build.
    """

    # live_updates redraws the panel for changes made elsewhere: editor messages, or finalization
    # through the draft's topic. retain_routed_on_timeout keeps Reopen usable after it expires.
    policy = ResponseSpec(
        audience="personal",
        timeout=600,
        live_updates=True,
        retain_routed_on_timeout=True,
        session=SessionSpec("draft"),
        max_messages=2,
    )

    def __init__(self, workspace: DraftWorkspace) -> None:
        self.session_id: UUID | None = None
        super().__init__(workspace)
        self.contribute(draft.checks, self._date_checks)
        self.contribute(draft.checks, self._door_checks)
        self.install(partial(DraftSchematics, workspace))
        self.fill = self.own(SchematicFill(workspace))
        self.card = LiveCard(self._draw_card)
        self.impact = RecordImpact(self._record_preview, self.open_tool)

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
        render_card: CardRenderer,
        resolve_actor: Callable[[], Awaitable[Actor]],
        notice: ui.TextLike = "",
    ) -> Self:
        """Open the saved answers in the current editor.

        Catalogue options are loaded up front so the summary can show their labels.

        Args:
            render_card: Draws the build card at the top of the panel.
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
    def render(self) -> ui.DocumentLike[ComponentsV2Target, Any]:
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
                        DraftEditorScreen.open_draft.takeover_id(draft_id=ws.draft_id, session=self.session_id),
                        key="reopen",
                    ),
                    key="draft-reopen",
                    overflow="menu",
                ),
            )
        phase = ws.phase
        header = _header(ws, phase, self.mention)
        if phase in EDITABLE_PHASES:
            return (
                header,
                ui.note(self._tips()),
                self.card,
                self.impact if ws.category in BuildKind else None,
                ui.section(
                    *self._controls(phase),
                    accent=ui.Tone.WARNING if phase is Phase.NEEDS_CHANGES else ui.AccentRole.BRAND,
                ),
                *ws.edits.controls(),
            )
        accent = {
            Phase.CREATING: ui.AccentRole.BRAND,
            Phase.DONE: ui.Tone.SUCCESS,
            Phase.EXPIRED: ui.Tone.DANGER,
        }[phase]
        return (
            ui.section(header, ui.divider().keep_with_next(), *self._summary(phase), accent=accent),
            *ws.edits.refresh_controls(),
        )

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

    def _controls(self, phase: Phase) -> list[Any]:
        """The files, what is still missing, a button for each part of the form, and Submit."""
        ws = self.workspace
        children: list[Any] = []
        if attachments := ws.attachments:
            files = files_text(ws, files=attachments[:5])
            if (count := len(attachments) - 5) > 0:
                files = Text.join("\n", (files, CHROME.and_n_more(count)))
            children.append(ui.paragraph(files).truncate())
        if self.fill.reading:
            children.append(
                ui.status(tr(t"draft-reading-schematic = Reading your schematic to fill in empty answers…"))
            )
        edit = ui.action_row(
            *(self.edit_action(section.id, section.title) for section in ws.sections if section.id != FILES_SECTION),
            self.edit_action(FILES_SECTION, tr(t"editor-section-files = Files and sharing")),
            key="draft-edit-actions",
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
                    edit,
                    ui.paragraph(tr(t"draft-editor-waiting-hint = This message updates when your files are ready.")),
                    ui.actions(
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
            fields = field_names(ws.manifest, ws.category, missing)
            footer = md_tr(t"draft-editor-still-needed = **Still needed:** {fields}")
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
                edit,
                ui.actions(
                    not owner_submits
                    and ui.action(
                        tr(t"draft-editor-submit = Submit draft"),
                        sd.on_press(self._submit),
                        key="submit",
                        tone=ui.Tone.SUCCESS,
                        available=not missing,
                    ),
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
        children.append(ui.paragraph(files_text(ws)).truncate())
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

    @override
    async def _edit_section(self, section_id: str, event: PressEvent) -> None:
        if section_id != FILES_SECTION:
            await super()._edit_section(section_id, event)
        elif self.workspace.attachments:
            await self.open_tool(event, FilesEditorScreen(self.workspace))
        else:
            await present_add_files(self.workspace, event)

    async def _draw_card(self) -> ScreenNode:
        """The card other people will see, without files: they attach only once the build is created."""
        ws = self.workspace
        answers = ws.manifest.visible_answers(ws.category, ws.draft.snapshot.answers, origin=ws.draft.origin)
        definitions = {
            definition.stable_key: definition for definition in await (await ws.application()).tags.public_definitions()
        }
        build = preview_build(
            ws.category,
            answers,
            definitions,
            ReleaseCatalogue(
                MinecraftVersion.parse(option.value) for option in ws.option_sets.get("approved_source_versions", ())
            ),
            ai_generated=ws.draft.ingested,
        )
        build.predecessor_id = ws.draft.predecessor_id
        build.iteration_note = ws.draft.iteration_note
        return ws.render_card(build.copy_for_edit(source_messages=ws.draft.source_messages))

    async def _record_preview(self) -> RecordPreview:
        ws = self.workspace
        return await (await ws.application()).record_previews.draft(ws.draft.snapshot.id)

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
