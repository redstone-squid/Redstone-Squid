"""The private Discord editor for changing a saved build.

It edits a build through the same form, sections, and pickers as a submission draft (see
`squid.bot.submission.ui.sections`), using the edit view of the build form
(`squid.core.builds.form.build_edit_manifest`). Unlike a draft, nothing is saved
until the user asks:

1. Opening the editor turns the build into form answers (`BuildAnswers.of`).
2. Edits change those answers in a `BuildEditWorkspace`; Undo and Redo step through them.
3. Review changes lists only what differs from the saved build, and Apply changes saves the
   changed fields (`BuildAnswers.edited`) through the versioned build edit, which checks the
   revision the editor loaded so a concurrent change is reported instead of overwritten.
   A save is final for this editor: Undo and Redo start over from the saved build.

Restriction and pattern names that match no catalogue entry cannot be shown in a picker. The
editor lists them under their section and lets the user remove them; new names go through tag
proposals instead.
"""

from collections.abc import Awaitable, Callable, Iterable, Mapping
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, override
from uuid import UUID

import squid_ui as ui
import squid_ui.ext.discord as sd
from squid.bot.edit_controller import EditController
from squid.bot.edit_history import history_actions, history_controls
from squid.bot.submission.build_card import CardRenderer
from squid.bot.submission.ui.additions import Addition
from squid.bot.submission.ui.category_change import BuildCategoryEditor
from squid.bot.submission.ui.editor import BuildEditorScreen, EditorSection
from squid.bot.submission.ui.impact import ImpactScreen, RecordImpact
from squid.bot.submission.ui.sections import SectionAnswers, form_sections, problem_text
from squid.bot.ui import tr
from squid.core.actors import Actor
from squid.core.builds.application.edit_answers import BuildAnswers
from squid.core.builds.application.edit_values import BuildState
from squid.core.builds.application.edits import BUILD_EDIT, build_target
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.compatibility import BuildEditions
from squid.core.builds.domain.edit_policy import BuildEditDecision, decide_build_edit
from squid.core.builds.errors import BuildEditValidationError, InvalidBuildError
from squid.core.builds.form import ChoiceOption, FormField, FormManifest, FormSection, SubmissionOrigin
from squid.core.builds.models import Build
from squid.core.edits.domain import EditValues, RevisionConflictError
from squid.core.errors import JSONValue
from squid.core.records.application.preview import BuildProposal, RecordPreview
from squid.core.records.domain.models import BuildKind
from squid_i18n import Text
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
    SessionSpec,
    SubmitEvent,
)
from squid_ui.ext.discord.target_types import ComponentsV2Target

if TYPE_CHECKING:
    from squid.bot.app import RedstoneSquid

type OptionLoader = Callable[[str], Awaitable[tuple[ChoiceOption, ...]]]
"""Fetch the current choices of one option source, such as `approved_restrictions`."""

_CATEGORY_CHANGED = tr(t"build-editor-category-changed = This build's kind changed. Open a new editor.")


class BuildEditWorkspace(ui.Reactive):
    """A saved build's answers while they are being edited, shared by every message the editor opens.

    The workspace keeps the answers the build had when it was loaded (`saved`) and the edited
    answers (`staged`). Each change is a step in `history`. Nothing reaches the build until the
    screen saves `changes()`; after a save, `reset` starts again from the saved build.

    With `showcase_only`, the workspace offers only the showcase tags field, which is all a
    submitter may change once their build is no longer pending.
    """

    can_nominate_accounts: bool = ui.state()
    reported_versions: tuple[str, ...] = ui.state()
    saved: BuildAnswers = ui.state()
    saved_state: BuildState = ui.state()
    staged: Mapping[str, JSONValue] = ui.state({})
    """Edited answers keyed by field ID; a field the build has no value for holds None or []."""
    notice: ui.TextLike = ui.state("")
    option_sets: Mapping[str, tuple[ChoiceOption, ...]] = ui.state({})
    revision: int = ui.state(0)
    """Counts changes; a section modal compares it to notice that it was opened before an undo."""
    history = ui.runtime.history(limit=20)

    def __init__(
        self,
        build: Build,
        manifest: FormManifest,
        option_sets: Mapping[str, tuple[ChoiceOption, ...]],
        *,
        load_options: OptionLoader,
        showcase_only: bool = False,
        is_moderator: bool = True,
    ) -> None:
        """Start from `build`.

        `option_sets` must hold the restriction and pattern catalogues, which decide which of the
        build's names are resolved; other catalogues are fetched by `load_options` when needed.
        """
        self.manifest = manifest
        self.showcase_only = showcase_only
        self.is_moderator = is_moderator
        self.category = build.category.value.lower()
        self._load_options = load_options
        self.option_sets = dict(option_sets)
        self.reset(build)

    def reset(self, build: Build) -> None:
        """Discard edits and their history, and start again from `build` as saved."""
        self.can_nominate_accounts = build.submission_status is BuildStatus.PENDING
        self.reported_versions = build.reported_versions
        self.saved = BuildAnswers.of(build, self.option_sets)
        self.saved_state = BuildState.of(build)
        self.staged = dict(self.saved.answers)
        self.notice = ""
        self.history.clear()

    editing_saved_build = True

    @property
    def origin(self) -> SubmissionOrigin:
        return SubmissionOrigin.DISCORD

    @property
    def editions(self) -> BuildEditions:
        return BuildEditions.from_answers(self.answers, self.reported_versions)

    @property
    def answers(self) -> dict[str, JSONValue]:
        """Return a fresh shallow copy of the normalized answers."""
        return dict(self._normalized_answers)

    @ui.computed
    def _normalized_answers(self) -> Mapping[str, JSONValue]:
        return MappingProxyType(self.manifest.apply_defaults(self.category, self.staged, origin=self.origin))

    @property
    def stored_answers(self) -> Mapping[str, JSONValue]:
        return self.staged

    @ui.computed
    def fields(self) -> tuple[FormField, ...]:
        answers = self._normalized_answers
        return tuple(
            field
            for field in self.manifest.fields_for(self.category)
            if field.is_visible(answers, self.origin)
            and (not self.showcase_only or field.id in {"community_tags", "new_community_tags", "measurements"})
            and (self.is_moderator or field.id != "credits")
        )

    @ui.computed
    def sections(self) -> tuple[FormSection, ...]:
        return form_sections(self.manifest, self.category, self.fields)

    def section(self, section_id: str) -> FormSection | None:
        return next((section for section in self.sections if section.id == section_id), None)

    @property
    def editable(self) -> bool:
        return True

    def history_actions(self) -> tuple[ui.semantic.Action[Request], ...]:
        return history_actions(self.history)

    async def load_options(self, fields: Iterable[FormField]) -> None:
        sources = {field.option_source for field in fields if field.option_source is not None}
        missing = sources - self.option_sets.keys()
        if missing:
            self.option_sets = {**self.option_sets, **{source: await self._load_options(source) for source in missing}}

    async def save_values(
        self, transaction: Transaction, values: Mapping[str, JSONValue], *, base_revision: int | None = None
    ) -> None:
        """Stage several answers as one undoable step; invalid values stage nothing and set `notice`.

        Must run inside a UI action, which records the step in `history`.
        """
        if base_revision is not None and base_revision != self.revision:
            self.notice = tr(t"build-editor-stale-form = These answers changed while the form was open. Open it again.")
            return
        if (problem := self._problem(values)) is not None:
            self.notice = problem
            return
        self.staged = {**self.staged, **values}
        self.revision += 1
        self.notice = ""
        self.history.record(transaction, tr(t"build-edit-history-fields = Edit build fields"))

    def discard(self, transaction: Transaction) -> None:
        """Put back the saved answers as one undoable step."""
        self.staged = dict(self.saved.answers)
        self.revision += 1
        self.notice = ""
        self.history.record(transaction, tr(t"build-edit-history-discard = Discard changes"))

    def prefill(self, values: Mapping[str, JSONValue]) -> TextLike | None:
        """Stage answers before the editor is shown, outside history; return why they are invalid, if they are."""
        if (problem := self._problem(values)) is not None:
            return problem
        self.staged = {**self.staged, **values}
        return None

    def _problem(self, values: Mapping[str, JSONValue]) -> TextLike | None:
        """Describe issues the candidate adds or changes relative to the saved build."""
        errors = self.manifest.validate_transition(
            self.category, self.saved.answers, {**self.staged, **values}, origin=self.origin
        )
        return self.describe_issues(errors) if errors else None

    def describe_issues(self, issues: Mapping[str, str]) -> Text:
        """Render field validation issues using this editor's labels."""
        labels = {field.id: field.label for field in self.manifest.fields_for(self.category)}
        return Text.join(
            "\n",
            (
                Text.join("", (md(t"**{labels.get(field_id, field_id)}**"), ": ", problem_text(reason)))
                for field_id, reason in issues.items()
            ),
        )

    def changed_fields(self) -> frozenset[str]:
        """IDs of fields whose staged answer differs from the saved one."""
        return frozenset(
            field.id for field in self.fields if self.staged.get(field.id) != self.saved.answers.get(field.id)
        )

    def edited(self) -> BuildState:
        """The saved build's state with the staged answers."""
        return self.saved.edited(self.saved_state, self.staged, self.option_sets)

    def changes(self) -> dict[str, JSONValue]:
        """The edit to save; empty when nothing differs from the saved build."""
        return self.saved_state.diff(self.edited())


class BuildEditScreen(BuildEditorScreen[None, BuildEditWorkspace]):
    """Edit a saved build's sections, review the changes, and save them as one edit.

    The loaded build follows its topic so the card preview stays current, while staged answers
    keep the revision they were loaded at. Saving checks current authority and that revision; on
    a conflict the user can reload, which discards staged answers. The editor stays open after a
    save for further edits. It never closes itself; Discord's Dismiss or the timeout does.
    """

    policy = ResponseSpec(
        timeout=900, live_updates=True, retain_routed_on_timeout=True, session=SessionSpec("build-edit")
    )

    _base_revision: int = ui.state(0)
    comment: str = ui.state("")
    confirming: bool = ui.state(False)
    saved: bool = ui.state(False)
    """A save applied directly; shown until the next staged change."""
    conflict: bool = ui.state(False)
    """The build changed after the staged answers were loaded, so they cannot be saved."""

    def __init__(
        self,
        build: Build,
        client: RedstoneSquid,
        workspace: BuildEditWorkspace,
        *,
        node: ScreenNode | None = None,
        authorize: Callable[[], Awaitable[bool]],
        actor: Callable[[], Awaitable[Actor]],
        render_build: CardRenderer,
        refresh_posts: Callable[[int], Awaitable[None]],
        changes: Topic | None = None,
        recovered: bool = False,
        session_id: UUID | None = None,
        can_reclassify: bool = False,
    ) -> None:
        # ORM identity columns may still be None before flush.
        if build.id is None:  # pyright: ignore[reportUnnecessaryComparison]
            message = "only saved builds can be edited"
            raise ValueError(message)
        self._seed: tuple[Build, ScreenNode | None] | None = (build, node)
        self._changes = changes
        self._build_id: int = build.id
        self._base_revision = build.revision
        super().__init__(workspace)
        self._authorize = authorize
        self.controller = EditController(client, actor, self._refresh_saved)
        self._render_build = render_build
        self._refresh_posts = refresh_posts
        self._recovered = recovered
        self.session_id = session_id
        self._can_reclassify = can_reclassify

    @ui.resource(pending=ui.resources.PendingMode.ATOMIC)
    async def projection(self) -> tuple[Build, ScreenNode | None]:
        """Load the edited build and keep its preview current with the build topic."""
        if self._changes is not None:
            self._changes.watch()
        seed, self._seed = self._seed, None
        if seed is not None:
            return seed
        latest = await (await self.controller.application()).builds.get(self._build_id)
        if latest is None:
            message = f"build {self._build_id} no longer exists"
            raise LookupError(message)
        return latest, self._render_build(latest)

    @property
    def build(self) -> Build:
        if self._seed is not None:
            return self._seed[0]
        if (projection := self.projection.latest_ready) is not None:
            return projection.value[0]
        message = "this editor has not loaded a build yet"
        raise ui.resources.ResourceNotReadyError(message)

    async def may_edit(self) -> bool:
        """Recheck whether the actor may currently edit this build."""
        return await self._authorize()

    @override
    def render(self) -> ui.DocumentLike[ComponentsV2Target, Request]:
        if self.expired:
            return self._restart(tr(t"build-editor-expired = This editor expired. Unsaved changes were discarded."))
        if self.projection.latest_ready is None and self._seed is None:
            return self._restart(tr(t"search-build-load-failed = Could not load this build."))
        ws = self.workspace
        if self.build.category.value.lower() != ws.category:
            return self._restart(_CATEGORY_CHANGED)
        nodes: list[ScreenNode] = []
        if self._recovered:
            nodes.append(
                ui.status(
                    tr(
                        t"build-editor-reloaded-discarded-changes = Fresh "
                        t"editor loaded. Unsaved changes from the previous editor were discarded."
                    ),
                    tone=ui.Tone.WARNING,
                )
            )
        has_changes = bool(ws.changes())
        if self.conflict:
            description: TextLike = tr(
                t"build-editor-concurrent-change = This build "
                t"changed while you were editing. Reload the latest version; your staged changes will "
                t"be discarded."
            )
        elif ws.notice:
            description = ws.notice
        elif self.confirming and not has_changes:
            description = tr(t"bot-submission-ui-views-no-changes-to-review-yet = No changes to review yet.")
        elif self.confirming:
            description = tr(t"build-editor-review-hint = Review the changed values below.")
        elif self.saved and not has_changes:
            description = tr(t"build-editor-saved = Changes saved.")
        else:
            description = tr(
                t"build-editor-staging-hint = Edit each section, then review and save. Changes are not saved yet."
            )
        children: list[Any] = [
            ui.heading(
                tr(t"build-editor-edit-tags = Edit tags")
                if ws.showcase_only
                else tr(t"bot-submission-ui-views-edit-build = Edit build")
            ),
            ui.status(description, tone=self._tone(has_changes)),
            (hint := self.add_hint()) is not None and ui.note(hint),
            ui.divider().keep_with_next(),
            ui.paginated(
                *self.section_overview(self._review_sections() if self.confirming else self._sections()),
                key="edit-sections",
                title="",
            ),
        ]
        if self.confirming:
            label = tr(t"build-edit-comment = Public edit comment (optional)")
            if self.comment:
                children.append(ui.paragraph(md(t"{self.comment}")))
            children.append(
                ui.form_trigger(
                    label,
                    ui.forms.FormSpec[Request](
                        label,
                        (
                            ui.forms.TextAreaField(
                                key="comment", label=label, required=False, maximum=1000, default=self.comment
                            ),
                        ),
                    ),
                    key="comment",
                    on_submit=self._set_comment,
                )
            )
        children.extend(
            (
                ui.divider().keep_with_next(),
                ui.action_row(*self._actions(has_changes), key="build-edit-actions"),
            )
        )
        nodes.append(
            ui.section(*children, accent=ui.Tone.WARNING if self.conflict or ws.notice else ui.AccentRole.BRAND)
        )
        nodes.extend(history_controls(ws.history))
        nodes.extend(self.controller.refresh_controls())
        return nodes

    def _tone(self, has_changes: bool) -> ui.Tone:
        if self.conflict or self.workspace.notice:
            return ui.Tone.WARNING
        if self.saved and not has_changes and not self.confirming:
            return ui.Tone.SUCCESS
        return ui.Tone.NEUTRAL

    def _restart(self, reason: TextLike) -> tuple[ScreenNode, ...]:
        # Route registration imports the editor through opening.py, so resolve the route here.
        from squid.bot.submission.ui import controls as build_controls

        return (
            ui.status(reason, tone=ui.Tone.WARNING),
            ui.actions(
                ui.routed_action(
                    tr(t"build-editor-open-new-editor = Open new editor"),
                    build_controls.recover_build_editor.custom_id(build_id=self._build_id, session=self.session_id),
                    key="restart",
                ),
                key="build-edit-recovery",
                overflow="menu",
            ),
        )

    def _sections(self) -> list[EditorSection]:
        answers = SectionAnswers(self.workspace)
        return [EditorSection(section.id, answers.text(section)) for section in self.workspace.sections]

    def _review_sections(self) -> list[EditorSection]:
        """Only the changed fields, including cleared ones."""
        ws = self.workspace
        changed = ws.changed_fields()
        answers = SectionAnswers(ws)
        return [
            EditorSection(section.id, answers.text(FormSection(section.id, section.title, fields), show_empty=True))
            for section in ws.sections
            if (fields := tuple(field for field in section.fields if field.id in changed))
        ]

    def _actions(self, has_changes: bool) -> list[ui.semantic.Action | ui.semantic.RoutedAction]:
        """The last row: the main step first, then Preview, then the ways out."""
        actions: list[ui.semantic.Action | ui.semantic.RoutedAction] = []
        if self.confirming:
            fields = {name for name, _, _ in self.workspace.saved_state.changes_to(self.workspace.edited())}
            decision = decide_build_edit(
                fields,
                status=self.build.submission_status,
                is_maintainer=True,
                is_moderator=self.workspace.is_moderator,
            )
            actions.extend(
                (
                    ui.action(
                        tr(t"build-edit-submit-for-review = Submit for review")
                        if decision is BuildEditDecision.REVIEW
                        else tr(t"bot-submission-ui-views-apply-changes = Apply changes"),
                        sd.on_press(self._apply),
                        key="apply",
                        available=has_changes and decision is not BuildEditDecision.DENY,
                        tone=ui.Tone.SUCCESS,
                    ),
                )
            )
        else:
            actions.append(
                ui.action(
                    tr(t"bot-submission-ui-views-review-changes = Review changes"),
                    self._review,
                    key="review",
                    tone=ui.Tone.SUCCESS,
                    available=has_changes and not self.conflict,
                )
            )
        actions.append(ui.action(tr(t"draft-editor-preview = Preview"), sd.on_press(self._preview), key="preview"))
        if self._can_reclassify and not self.confirming:
            # A kind change saves a new revision, which would strand staged answers.
            actions.append(
                ui.routed_action(
                    tr(t"build-editor-change-kind = Change kind"),
                    BuildCategoryEditor.open.custom_id(build_id=self._build_id),
                    key="change-kind",
                    available=not has_changes,
                )
            )
        if self.confirming:
            actions.append(ui.action(tr(t"bot-submission-ui-views-back = Back"), self._unconfirm, key="unconfirm"))
        if self.conflict:
            actions.append(
                ui.action(tr(t"bot-submission-ui-views-reload-latest = Reload latest"), self._reload, key="reload")
            )
        elif not self.confirming:
            actions.append(
                ui.action(
                    tr(t"build-editor-discard = Discard changes"),
                    sd.on_press(self._discard),
                    key="discard",
                    available=has_changes,
                )
            )
        return actions

    @override
    async def _edit_section(self, section_id: str, event: PressEvent) -> None:
        if not await self._may_event(event):
            return
        await super()._edit_section(section_id, event)

    @property
    @override
    def addition_target(self) -> TextLike:
        build_id = self._build_id
        return tr(t"build-edit-add-target = Build #{build_id}")

    @property
    @override
    def takes_additions(self) -> bool:
        return super().takes_additions and not self.confirming and not self.conflict

    @override
    async def _add(self, event: ui.ActionEvent[Request], addition: Addition) -> None:
        if await self._may_event(event):
            await super()._add(event, addition)

    async def _record_preview(self) -> RecordPreview:
        proposal = BuildProposal(self._build_id, self._base_revision, self.workspace.changes())
        return await (await self.controller.application()).record_previews.proposal(proposal)

    async def _preview(self, event: PressEvent) -> None:
        records = self._record_preview if self.workspace.category in BuildKind else None
        await self.open_tool(event, BuildEditPreview(self._staged_card, records, authorize=self._may_event))

    def _staged_card(self) -> ScreenNode:
        """The build's card with the staged answers applied."""
        preview = self.build.copy_for_edit()
        staged = self.workspace.edited().spec
        preview.apply_spec(staged)
        if staged.compatibility != self.build.compatibility:
            preview.effective_version_names = list(self.build.reported_versions)
        return self._render_build(preview)

    async def _review(self, event: ui.ActionEventView) -> None:
        if not await self._may_event(event):
            return
        if not self.workspace.changes():
            return
        self.confirming = True

    async def _unconfirm(self, event: ui.ActionEventView) -> None:
        self.confirming = False

    async def _discard(self, event: PressEvent) -> None:
        self.workspace.discard(event.transaction)

    async def _set_comment(self, event: SubmitEvent) -> None:
        self.comment = str(event.values.get("comment") or "").strip()

    async def _apply(self, event: PressEvent) -> None:
        if not await self._may_event(event):
            return
        changes = self.workspace.changes()
        if not changes:
            return
        if self.comment:
            changes["comment"] = self.comment
        await event.acknowledge()
        try:
            result = await self.controller.bind(BUILD_EDIT, build_target(self._build_id), self._base_revision).save(
                EditValues.of(changes), tr(t"build-edit-history-save = Save build changes")
            )
        except RevisionConflictError:
            self.confirming = False
            self.conflict = True
        except BuildEditValidationError as error:
            self.confirming = False
            self.workspace.notice = self.workspace.describe_issues(error.issues)
        except InvalidBuildError as error:
            self.confirming = False
            self.workspace.notice = error.public_text()
        else:
            if (vote_id := result.outcome.review_vote_id) is not None:
                self.confirming = False
                self.workspace.notice = tr(t"build-edit-review-queued = Submitted for review as vote #{vote_id}.")
            else:
                self.saved = True

    async def _refresh_saved(self) -> None:
        """Start again from the saved build after a save, an undo of one, or a reload."""
        current = await (await self.controller.application()).builds.get(self._build_id)
        if current is None:
            raise LookupError(self._build_id)
        if current.category.value.lower() != self.workspace.category:
            await self.projection.reload()
            return
        self.workspace.reset(current)
        self.comment = ""
        self.confirming = False
        self.conflict = False
        self._base_revision = current.revision
        node = self._render_build(current)
        if self._seed is not None:
            self._seed = (current, node)
        else:
            self.projection.replace((current, node))
        await self._refresh_posts(self._build_id)

    async def _reload(self, event: ui.ActionEventView) -> None:
        await self.projection.reload()
        if not await self._may_event(event):
            return
        await event.acknowledge()
        self.controller.forget({build_target(self._build_id).identity})
        await self.controller.refresh()

    async def _may_event(self, event: ui.interactions.ActionResponder) -> bool:
        if self.build.category.value.lower() != self.workspace.category:
            await event.notice(_CATEGORY_CHANGED)
            return False
        if not await self.may_edit():
            await event.notice(
                tr(
                    t"build-editor-edit-access-required-views = Only the build's "
                    t"submitter or a trusted staff member can edit it."
                )
            )
            return False
        return True


class BuildEditPreview(Screen[None]):
    """Show the build card with the staged changes, without saving them, then their record impact.

    Both follow the staged answers while the message is open.
    """

    policy = ResponseSpec(
        audience="personal", timeout=600, live_updates=True, session=SessionSpec("build-preview"), max_messages=2
    )

    def __init__(
        self,
        staged_card: Callable[[], ScreenNode],
        records: Callable[[], Awaitable[RecordPreview]] | None,
        *,
        authorize: Callable[[PressEvent], Awaitable[bool]],
    ) -> None:
        """`records` previews the edit's records; None for a build kind without records."""
        self.staged_card = staged_card
        self.impact = None if records is None else RecordImpact(records, self._open_details, authorize=authorize)

    @ui.computed
    def card(self) -> ScreenNode:
        return self.staged_card()

    @override
    def render(self) -> ui.DocumentLike[ComponentsV2Target, Any]:
        return (
            self.card,
            self.impact,
            ui.actions(
                ui.action(tr(t"draft-editor-done = Done"), self._done, key="done"),
                key="preview-actions",
                overflow="menu",
            ),
        )

    async def _open_details(self, event: PressEvent, details: ImpactScreen) -> None:
        await self.open_child(event, details, on_result=self._details_closed)

    async def _details_closed(self, event: ScreenResultEvent[None]) -> None:
        """The comparison is read-only."""

    async def _done(self, event: PressEvent) -> None:
        self.complete(event, None)
