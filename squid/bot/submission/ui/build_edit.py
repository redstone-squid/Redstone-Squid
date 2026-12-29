"""The private Discord editor for changing a saved build.

It edits a build through the same form, sections, and pickers as a submission draft (see
`squid.bot.submission.ui.sections`), using the edit view of the build form
(`squid.core.builds.form.build_edit_manifest`). Unlike a draft, the build
changes only when the user asks:

1. Opening the editor turns the build into form answers (`BuildAnswers.of`).
2. Edits change those answers in a `BuildEditWorkspace`; Undo and Redo step through them.
3. Review changes lists only what differs from the saved build, and Apply changes saves the
   changed fields (`BuildAnswers.edited`) through the versioned build edit, which checks the
   revision the editor loaded so a concurrent change is reported instead of overwritten.
   A save is final for this editor: Undo and Redo start over from the saved build.

Unsaved changes are stored for a week (`StagedEditKeeper`), and opening an editor for the same
build brings them back. A field that someone else changed meanwhile keeps their value.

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
from squid.bot.submission.ui.editor import BuildEditorScreen
from squid.bot.submission.ui.impact import RecordImpact
from squid.bot.submission.ui.live_card import LiveCard
from squid.bot.submission.ui.sections import EditorSection, SectionAnswers, editor_sections, problem_text
from squid.bot.submission.ui.staged_edits import StagedEditKeeper
from squid.bot.ui import tr
from squid.core.actors import Actor
from squid.core.builds.application.edit_answers import BuildAnswers
from squid.core.builds.application.edit_values import BuildState
from squid.core.builds.application.edits import BUILD_EDIT
from squid.core.builds.application.staged_edits import StagedAnswer, StagedAnswers, StagedBuildEdits
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.compatibility import BuildEditions
from squid.core.builds.domain.edit_policy import BuildEditDecision, decide_build_edit
from squid.core.builds.errors import BuildEditValidationError, InvalidBuildError
from squid.core.builds.form import ChoiceOption, FormField, FormManifest, SubmissionOrigin
from squid.core.builds.models import Build
from squid.core.edits.domain import EditTarget, EditValues, RevisionConflictError
from squid.core.errors import JSONValue, ValidationError
from squid.core.records.application.preview import BuildProposal, RecordPreview
from squid.core.records.domain.models import BuildKind
from squid.core.submissions.application.build_target import ResolvedTags
from squid_i18n import Text
from squid_reactivity.topics import Topic
from squid_reactivity.transactions import Transaction
from squid_ui.content.text import TextLike, md
from squid_ui.ext.discord import (
    PressEvent,
    Request,
    ResponseSpec,
    ScreenNode,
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

    reported_versions: tuple[str, ...] = ui.state()
    saved: BuildAnswers = ui.state()
    saved_state: BuildState = ui.state()
    staged: Mapping[str, JSONValue] = ui.state({})
    """Edited answers keyed by field ID; a field the build has no value for holds None or []."""
    notice: ui.TextLike = ui.state("")
    option_sets: Mapping[str, tuple[ChoiceOption, ...]] = ui.state({})
    revision: int = ui.state(0)
    """Identify the answers shown in a modal. Undo and redo each get a fresh revision."""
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
        self.may_edit_credits = is_moderator or build.submission_status is BuildStatus.APPROVED
        self.category = build.category.value.lower()
        self._load_options = load_options
        self.option_sets = dict(option_sets)
        # Undo restores answers only. Restoring a revision could let an old modal
        # overwrite a different edit made after undo.
        self._edits = self.history.project(read=lambda: self.staged, restore=self._replace_answers)
        self.reset(build)

    def reset(self, build: Build) -> None:
        """Discard edits and their history, and start again from `build` as saved."""
        self.reported_versions = build.reported_versions
        self.saved = BuildAnswers.of(build, self.option_sets)
        self.saved_state = BuildState.of(build)
        self._replace_answers(dict(self.saved.answers))
        self.history.clear()

    def _replace_answers(self, answers: Mapping[str, JSONValue]) -> None:
        self.staged = answers
        self.revision += 1
        self.notice = ""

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
            and (self.may_edit_credits or field.id != "credits")
        )

    @ui.computed
    def sections(self) -> tuple[EditorSection, ...]:
        return editor_sections(self.manifest, self.category, self.fields)

    def section(self, section_id: str) -> EditorSection | None:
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
        staged = {**self.staged, **values}
        if staged == self.staged:
            self.notice = ""
            return
        self._edits.record(transaction, tr(t"build-edit-history-fields = Edit build fields"))
        self._replace_answers(staged)

    def discard(self, transaction: Transaction) -> None:
        """Put back the saved answers as one undoable step."""
        self._edits.record(transaction, tr(t"build-edit-history-discard = Discard changes"))
        self._replace_answers(dict(self.saved.answers))

    def prefill(self, values: Mapping[str, JSONValue]) -> TextLike | None:
        """Stage answers before the editor is shown, outside history; return why they are invalid, if they are."""
        if (problem := self._problem(values)) is not None:
            return problem
        self._replace_answers({**self.staged, **values})
        return None

    @ui.computed
    def unsaved(self) -> StagedAnswers:
        """Every staged answer that differs from the saved one, for `restore`."""
        saved, staged = self.saved.answers, self.staged
        return {
            key: StagedAnswer(saved.get(key), staged.get(key))
            for key in sorted(saved.keys() | staged.keys())
            if saved.get(key) != staged.get(key)
        }

    def restore(self, unsaved: StagedAnswers) -> TextLike | None:
        """Stage changes made in an earlier editor, outside history, and describe what came back.

        Fields whose saved answer changed since, or that this editor can't change, are left alone.
        """
        if not unsaved:
            return None
        available = {field.id: field.label for field in self.manifest.fields_for(self.category)}
        if not self.may_edit_credits:
            available.pop("credits", None)
        kept = {
            key: answer.after
            for key, answer in unsaved.items()
            if key in available and self.saved.answers.get(key) == answer.before
        }
        previous = self.staged
        try:
            restored = bool(kept) and self.prefill(kept) is None and bool(self.changes())
        except ValidationError:  # A chosen catalogue option is gone.
            restored = False
        if not restored:
            self._replace_answers(previous)
            return tr(
                t"build-editor-restore-failed = Your unsaved changes no longer fit this build, so they were dropped."
            )
        if dropped := [available.get(key, key) for key in unsaved if key not in kept]:
            names = Text.join(", ", dropped)
            return tr(
                t"build-editor-restored-some = Your unsaved changes are back, except for fields "
                t"that changed since: {names}."
            )
        return tr(t"build-editor-restored = Your unsaved changes are back. Review them to save.")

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
    """Edit a saved build beside its card, review the changes, and save them as one edit.

    The card shows the staged answers, with their record impact under it once there are any.

    The loaded build follows its topic so the card preview stays current, while staged answers
    keep the revision they were loaded at. Saving checks current authority and that revision; on
    a conflict the user can reload, which keeps their changes to fields nobody else changed. The
    editor stays open after a save for further edits. It never closes itself; Discord's Dismiss
    or the timeout does.
    """

    policy = ResponseSpec(timeout=900, live_updates=True, session=SessionSpec("build-edit"), max_messages=2)

    _base_revision: int = ui.state(0)
    comment: str = ui.state("")
    confirming: bool = ui.state(False)
    saved: bool = ui.state(False)
    """The last save went through; shown until the next staged change."""
    review_vote_id: int | None = ui.state(None)
    """The vote deciding the last save, when it needed review instead of applying at once."""
    conflict: bool = ui.state(False)
    """The build changed after the staged answers were loaded, so they cannot be saved."""
    restored: TextLike | None = ui.state(None)
    """What came back from an earlier editor; shown until the next staged change."""
    _restored_revision: int = ui.state(0)

    def __init__(
        self,
        build: Build,
        client: RedstoneSquid,
        workspace: BuildEditWorkspace,
        *,
        authorize: Callable[[], Awaitable[bool]],
        actor: Callable[[], Awaitable[Actor]],
        render_build: CardRenderer,
        refresh_posts: Callable[[int], Awaitable[None]],
        changes: Topic | None = None,
        unsaved: StagedAnswers | None = None,
        staged_edits: StagedBuildEdits | None = None,
        session_id: UUID | None = None,
        can_reclassify: bool = False,
    ) -> None:
        # ORM identity columns may still be None before flush.
        if build.id is None:  # pyright: ignore[reportUnnecessaryComparison]
            message = "only saved builds can be edited"
            raise ValueError(message)
        self._seed: Build | None = build
        self._changes = changes
        self._build_id: int = build.id
        self._base_revision = build.revision
        super().__init__(workspace)
        self._authorize = authorize
        self.controller = EditController(client, actor, self._refresh_saved)
        self._render_build = render_build
        self._refresh_posts = refresh_posts
        self.restored = workspace.restore(unsaved or {})
        self._restored_revision = workspace.revision
        self._keeper = (
            None
            if staged_edits is None
            else self.own(StagedEditKeeper(workspace, staged_edits, self._build_id, unsaved or {}))
        )
        self.session_id = session_id
        self._can_reclassify = can_reclassify
        self.card = LiveCard(self._draw_card)
        self.impact = RecordImpact(self._record_preview, self.open_tool, authorize=self._may_event)

    @ui.resource(pending=ui.resources.PendingMode.ATOMIC)
    async def projection(self) -> Build:
        """Load the edited build and keep its card current with the build topic."""
        if self._changes is not None:
            self._changes.watch()
        seed, self._seed = self._seed, None
        if seed is not None:
            return seed
        latest = await (await self.controller.application()).builds.get(self._build_id)
        if latest is None:
            message = f"build {self._build_id} no longer exists"
            raise LookupError(message)
        return latest

    @property
    def build(self) -> Build:
        if self._seed is not None:
            return self._seed
        return self.projection.latest_value

    async def may_edit(self) -> bool:
        """Recheck whether the actor may currently edit this build."""
        return await self._authorize()

    @override
    def render(self) -> ui.DocumentLike[ComponentsV2Target, Request]:
        if self.expired:
            return self._restart(self._expired_text())
        if self.projection.latest_ready is None and self._seed is None:
            return self._restart(tr(t"search-build-load-failed = Could not load this build."))
        ws = self.workspace
        if self.build.category.value.lower() != ws.category:
            return self._restart(_CATEGORY_CHANGED)
        nodes: list[Any] = []
        has_changes = bool(ws.changes())
        if self.conflict:
            description: TextLike = tr(
                t"build-editor-concurrent-change = This build "
                t"changed while you were editing. Reload the latest version. Your changes stay, except to "
                t"fields that someone else changed."
            )
        elif ws.notice:
            description = ws.notice
        elif self.confirming and not has_changes:
            description = tr(t"bot-submission-ui-views-no-changes-to-review-yet = No changes to review yet.")
        elif self.confirming:
            description = tr(t"build-editor-review-hint = Review the changed values below.")
        elif self.saved and not has_changes and (vote_id := self.review_vote_id) is not None:
            description = tr(t"build-edit-review-queued = Submitted for review as vote #{vote_id}.")
        elif self.saved and not has_changes:
            description = tr(t"build-editor-saved = Changes saved.")
        elif self.restored is not None and ws.revision == self._restored_revision:
            description = self.restored
        else:
            description = tr(t"build-editor-staging-hint = Changes appear on the card above. Review them to save.")
        children: list[Any] = [
            ui.heading(
                tr(t"build-editor-edit-tags = Edit tags")
                if ws.showcase_only
                else tr(t"bot-submission-ui-views-edit-build = Edit build")
            ),
            ui.status(description, tone=self._tone(has_changes)),
            (hint := self.add_hint()) is not None and ui.note(hint),
            ui.paginated(*self._review_rows(), key="edit-sections", title="")
            if self.confirming
            else ui.action_row(
                *(self.edit_action(section.id, section.title) for section in ws.sections), key="edit-parts"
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
        if not self.confirming:
            nodes.append(self.card)
            if has_changes and not self.conflict and ws.category in BuildKind:
                nodes.append(self.impact)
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

    def _expired_text(self) -> TextLike:
        if not self.workspace.unsaved:
            return tr(t"build-editor-expired-unchanged = This editor expired.")
        if self._keeper is not None and self._keeper.up_to_date:
            return tr(
                t"build-editor-expired-kept = This editor expired. Your unsaved changes are kept for a week, "
                t"and come back when you edit this build again."
            )
        return tr(t"build-editor-expired = This editor expired. Unsaved changes were discarded.")

    def _restart(self, reason: TextLike) -> tuple[ScreenNode, ...]:
        # Route registration imports the editor through opening.py, so resolve the route here.
        from squid.bot.submission.ui import controls as build_controls

        return (
            ui.status(reason, tone=ui.Tone.WARNING),
            ui.actions(
                ui.action(
                    tr(t"build-editor-open-new-editor = Open new editor"),
                    build_controls.edit_build.bind(build_id=self._build_id, session=self.session_id),
                    key="restart",
                    in_place=True,
                ),
                key="build-edit-recovery",
                overflow="menu",
            ),
        )

    def _review_rows(self) -> list[ScreenNode]:
        """Only the changed fields, including cleared ones, each part with its button."""
        ws = self.workspace
        changed = ws.changed_fields()
        answers = SectionAnswers(ws)
        return [
            ui.cluster(
                ui.paragraph(answers.text(section, fields)),
                ui.action_row(self.edit_action(section.id, tr(t"draft-editor-edit = Edit"))),
                scope=section.id,
            ).unbreakable()
            for section in ws.sections
            if (fields := [field for field in section.fields if field.id in changed])
        ]

    def _actions(self, has_changes: bool) -> list[ui.semantic.Action]:
        """The last row: the main step first, then the ways out."""
        actions: list[ui.semantic.Action] = []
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
        if self._can_reclassify and not self.confirming:
            # A kind change saves a new revision, which would strand staged answers.
            actions.append(
                ui.action(
                    tr(t"build-editor-change-kind = Change kind"),
                    BuildCategoryEditor.open.bind(build_id=self._build_id),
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

    async def _draw_card(self) -> ScreenNode:
        """The build's card with the staged answers applied."""
        preview = self.build.copy_for_edit()
        staged = self.workspace.edited().spec
        preview.apply_spec(staged)
        if self.workspace.changed_fields() & {"restrictions", "patterns", "community_tags", "measurements"}:
            tags = (await self.controller.application()).tags
            definitions = {definition.stable_key: definition for definition in await tags.public_definitions()}
            preview.tags = list(ResolvedTags.of_answers(self.workspace.staged, definitions).assignments)
        if staged.compatibility != self.build.compatibility:
            preview.project_releases()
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
        self.saved = False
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
            result = await self.controller.bind(BUILD_EDIT, EditTarget.build(self._build_id), self._base_revision).save(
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
            self.review_vote_id = result.outcome.review_vote_id
            self.confirming = False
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
        self.saved = False
        self._base_revision = current.revision
        if self._seed is not None:
            self._seed = current
        else:
            self.projection.replace(current)
        await self._refresh_posts(self._build_id)

    async def _reload(self, event: ui.ActionEventView) -> None:
        await self.projection.reload()
        if not await self._may_event(event):
            return
        await event.acknowledge()
        self.controller.forget({EditTarget.build(self._build_id).identity})
        unsaved = self.workspace.unsaved
        await self.controller.refresh()
        self.restored = self.workspace.restore(unsaved)
        self._restored_revision = self.workspace.revision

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
