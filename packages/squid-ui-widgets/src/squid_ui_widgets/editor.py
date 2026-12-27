"""Section-oriented editing over forms and nested pure machines."""

from collections.abc import Awaitable, Callable, Iterable, Mapping
from contextvars import ContextVar
from copy import copy
from dataclasses import dataclass, replace
from dataclasses import field as dataclass_field
from functools import cached_property
from types import MappingProxyType
from typing import Any, Generic, TypeVar, cast

from squid_ui.authoring.semantic import (
    Action,
    ControlOverflow,
    Document,
    DocumentLike,
    FormTrigger,
    LayoutNode,
    Status,
    Tone,
)
from squid_ui.chrome import Chrome
from squid_ui.chrome import default as default_chrome
from squid_ui.content.text import Text, TextLike
from squid_ui.factories import actions as build_actions
from squid_ui.factories import heading, paginated, paragraph, stack, status
from squid_ui.interactions.forms import (
    ChoiceField,
    FieldError,
    Form,
    FormError,
    FormField,
    FormIssue,
    FormLike,
    FormSpec,
    MultiChoiceField,
    TextField,
)
from squid_ui.target_types import RenderTarget
from squid_ui_widgets._actions import MachineKeySegment, keyed_action, match_keyed_action, page_index
from squid_ui_widgets._content import ContentLike, answer_text, normalize_content, require_key
from squid_ui_widgets.collection import CollectionEditor
from squid_ui_widgets.commit import CommitMode
from squid_ui_widgets.drivers import (
    ComponentDriver,
    FormPresentingMachine,
    FormValues,
    MachineControls,
    NestedAction,
    ScopedDriver,
    StateMachine,
    TransitionEvent,
)
from squid_ui_widgets.multi_choice import MultiChoice

type EditorValues = FormValues
type EditorCommitHandler[ContextT = object] = Callable[
    [TransitionEvent[EditorState, ContextT], EditorValues, frozenset[str]], Awaitable[None]
]

# PEP 695 infers variance but cannot require it. Sections must remain contravariant in
# their render target so portable sections compose into target-specific editors.
ContextT = TypeVar("ContextT", contravariant=True, default=object)
StateT = TypeVar("StateT")
ValueT = TypeVar("ValueT")
RenderTargetT = TypeVar("RenderTargetT", bound=RenderTarget, contravariant=True, default=RenderTarget)


@dataclass(frozen=True, slots=True)
class EditorSectionState:
    """One section's interaction state and last committed projected value."""

    key: MachineKeySegment
    state: object
    committed: object


@dataclass(frozen=True, slots=True)
class EditorState:
    """Every section state plus the nested workspace currently open."""

    sections: tuple[EditorSectionState, ...]
    editing: MachineKeySegment | None = None
    page: int = 0


class EditorSection(Generic[StateT, ValueT, RenderTargetT, ContextT]):
    """Describe how one editor section turns interaction state into an application value.

    ``load`` builds state from a value; ``dump`` extracts the value to summarize or commit.
    A nested picker can therefore retain its current page without including that page in
    the edited value. Use ``from_form`` for a form or ``from_machine`` for a nested machine.
    """

    def __init__(
        self,
        key: str,
        label: TextLike,
        *,
        initial: StateT,
        load: Callable[[ValueT], StateT],
        dump: Callable[[StateT], ValueT],
        summary: Callable[[ValueT], TextLike],
        machine: StateMachine[StateT, RenderTargetT, ContextT] | None = None,
        form: FormSpec[Any] | None = None,
        issues: Callable[[StateT], Iterable[FormIssue]] | None = None,
    ) -> None:
        if (form is None) == (machine is None):
            message = "EditorSection needs exactly one form or nested machine"
            raise ValueError(message)
        label = Text(label)
        self.key = MachineKeySegment(key, name="EditorSection.key")
        self.label = label
        self.initial = initial
        self.load = load
        self.dump = dump
        self.summary = summary
        self.machine = machine
        if isinstance(self.machine, MultiChoice | Editor) and self.machine.commit is CommitMode.EXPLICIT:
            # The outer editor owns Save. Keep standalone uses of this machine
            # and their own Apply or Save button unchanged.
            nested = copy(cast(MultiChoice | Editor[Any, Any], machine))
            nested.commit = CommitMode.IMMEDIATE
            self.machine = cast(StateMachine[StateT, RenderTargetT, ContextT], nested)
        self.form = form
        self.issues = issues

    @classmethod
    def from_form(
        cls,
        key: str,
        label: TextLike,
        form: FormLike[Any],
        *,
        summary: Callable[[FormValues], TextLike] | None = None,
    ) -> EditorSection[tuple[tuple[str, object], ...], FormValues, RenderTarget]:
        """Adapt a form schema into a section, initially using its prefill and defaults.

        Loading a supplied mapping rejects unknown fields and fills omitted fields with
        None; it does not merge that mapping with the initial defaults.
        """
        spec = form.spec() if isinstance(form, Form) else form
        initial_values = {
            field.key: spec.prefill.get(field.key, field.default)
            for field in spec.items
            if isinstance(field, FormField)
        }

        def load(value: FormValues) -> tuple[tuple[str, object], ...]:
            if not isinstance(value, Mapping):
                message = f"Editor section {key!r} needs a mapping value"
                raise TypeError(message)
            known = set(spec.field_keys)
            unknown = set(value) - known
            if unknown:
                message = f"Editor section {key!r} values contain unknown fields: {sorted(unknown)!r}"
                raise ValueError(message)
            return tuple((field_key, value.get(field_key)) for field_key in spec.field_keys)

        def dump(state: tuple[tuple[str, object], ...]) -> FormValues:
            return MappingProxyType(dict(state))

        def default_summary(value: FormValues) -> TextLike:
            parts = []
            for field in spec.items:
                if not isinstance(field, FormField):
                    continue
                answer = answer_text(field, value.get(field.key))
                assert field.label is not None
                parts.append(Text(field.label) + ": " + (answer if answer is not None else "—"))
            return Text.join(" · ", parts)

        return EditorSection[tuple[tuple[str, object], ...], FormValues, RenderTarget](
            key,
            label,
            initial=tuple(initial_values.items()),
            load=load,
            dump=dump,
            summary=summary or default_summary,
            form=spec,
        )

    @classmethod
    def from_machine(
        cls,
        key: str,
        label: TextLike,
        machine: StateMachine[StateT, RenderTargetT, ContextT],
        *,
        load: Callable[[ValueT], StateT],
        dump: Callable[[StateT], ValueT],
        summary: Callable[[ValueT], TextLike],
        issues: Callable[[StateT], Iterable[FormIssue]] | None = None,
    ) -> EditorSection[StateT, ValueT, RenderTargetT, ContextT]:
        """Adapt a nested pure machine into an editor section.

        Dump the draft without navigation. For a MultiChoice, pair
        ``load=picker.initial_from`` with ``dump=lambda state: state.staged``
        so undo can restore even an incomplete selection. The editor owns
        Save and checks nested pickers, collections and editors unless issues overrides them.
        """
        section: EditorSection[StateT, ValueT, RenderTargetT, ContextT] = EditorSection(
            key,
            label,
            initial=machine.initial_state,
            load=load,
            dump=dump,
            summary=summary,
            machine=machine,
            issues=issues,
        )
        return section

    def value(self, state: EditorState) -> ValueT:
        """Return this section's current projected value."""
        slot = next((candidate for candidate in state.sections if candidate.key == self.key), None)
        if slot is None:
            message = f"Editor state does not contain section {self.key!r}"
            raise KeyError(message)
        return self.current(slot)

    def state_of(self, slot: EditorSectionState) -> StateT:
        """This section's interaction state, read from its slot.

        Slots store state as ``object`` because sections differ in state type. Only this
        section's ``initial``, ``load``, or machine transitions write its slot, so the
        value has this section's state type.
        """
        return cast(StateT, slot.state)

    def current(self, slot: EditorSectionState) -> ValueT:
        """The value the slot's state would commit now."""
        return self.dump(self.state_of(slot))

    def prefilled_form(self, value: ValueT) -> FormSpec[Any]:
        """Seed a form from the same projected value as its summary."""
        if self.form is None or not isinstance(value, Mapping):
            message = f"Editor section {self.key!r} needs a form and a mapping value"
            raise TypeError(message)
        if not all(isinstance(key, str) for key in value):
            message = f"Editor section {self.key!r} form value keys must be strings"
            raise TypeError(message)
        return self.form.with_prefill(value)


class Editor[RenderTargetT: RenderTarget = RenderTarget, ContextT = object]:
    """Edit form and nested-machine sections under one local commit boundary.

    The overview summarizes each section; Edit opens its form or nested machine. Current
    section state includes unfinished edits and navigation, while each section's ``dump``
    function extracts the value that Save should accept. ``dirty_sections`` compares those
    values with their last committed versions.

    Section and aggregate issues block commits. Valid edits commit immediately or on Save,
    depending on CommitMode. ``build_component(on_commit=...)`` reports accepted value
    changes for the host to persist. Form submissions must already be parsed and validated
    by the form pipeline before ``transition`` is called.
    """

    def __init__(
        self,
        title: TextLike,
        sections: Iterable[EditorSection[Any, Any, RenderTargetT, ContextT]],
        *,
        key: str = "editor",
        preview: Callable[[EditorValues], ContentLike[RenderTargetT, ContextT]] | None = None,
        commit: CommitMode = CommitMode.EXPLICIT,
        commit_label: TextLike | None = None,
        validate: Callable[[EditorValues], Iterable[FormIssue]] | None = None,
        layout: Callable[[EditorControls[RenderTargetT, ContextT]], DocumentLike[RenderTargetT, ContextT]]
        | None = None,
    ) -> None:
        title = Text(title)
        commit_label = None if commit_label is None else Text(commit_label)
        self.title = title
        self.key = require_key(key, name="Editor.key")
        self.sections = tuple(sections)
        if not self.sections:
            message = "Editor needs at least one section"
            raise ValueError(message)
        keys = [section.key for section in self.sections]
        if len(set(keys)) != len(keys):
            message = f"Editor section keys must be unique: {keys!r}"
            raise ValueError(message)
        self._sections = {section.key: section for section in self.sections}
        self.preview = preview
        self.commit = commit
        self.commit_label = commit_label
        self.validate = validate
        self.layout = layout
        self._initial_state = self._state_from({})

    @property
    def initial_state(self) -> EditorState:
        """Return state initialized from every section default."""
        return self._initial_state

    def initial_from(self, values: EditorValues) -> EditorState:
        """Build initial section states from keyed public values."""
        unknown = set(values) - set(self._sections)
        if unknown:
            message = f"Editor initial values contain unknown sections: {sorted(unknown)!r}"
            raise ValueError(message)
        return self._state_from(values)

    def _state_from(self, values: EditorValues) -> EditorState:
        """Load all sections from overrides layered on their defaults."""
        slots = []
        for section in self.sections:
            state = section.initial if section.key not in values else section.load(values[section.key])
            slots.append(EditorSectionState(section.key, state, section.dump(state)))
        return EditorState(tuple(slots))

    def build_component(
        self,
        *,
        initial: EditorValues | EditorState | None = None,
        on_commit: EditorCommitHandler[ContextT] | None = None,
    ) -> ComponentDriver[EditorState, RenderTargetT, ContextT]:
        """Build an in-memory editor and dispatch each committed value change once."""
        state = self.initial_from(initial) if isinstance(initial, Mapping) else initial

        async def changed(event: TransitionEvent[EditorState, ContextT]) -> None:
            if on_commit is None:
                return
            changed_keys = self._committed_changes(event.previous, event.state)
            if changed_keys:
                await on_commit(event, self.committed_values(event.state), changed_keys)

        if state is None:
            return ComponentDriver(self, on_change=changed)
        return ComponentDriver(self, initial=state, on_change=changed)

    def _slot(self, state: EditorState, key: MachineKeySegment) -> EditorSectionState | None:
        """Find one section slot by validated key."""
        return next((slot for slot in state.sections if slot.key == key), None)

    def _check_sections(self, draft: EditorState | EditorValues) -> None:
        keys = tuple(slot.key for slot in draft.sections) if isinstance(draft, EditorState) else tuple(draft)
        if len(keys) != len(self.sections) or set(keys) != self._sections.keys():
            message = f"Editor expects exactly the sections {tuple(self._sections)!r}, got {keys!r}"
            raise ValueError(message)

    def values(self, state: EditorState) -> EditorValues:
        """Project all current section states to their public values."""
        self._check_sections(state)
        return MappingProxyType({slot.key: self._sections[slot.key].current(slot) for slot in state.sections})

    def restore_values(self, state: EditorState, values: EditorValues) -> EditorState:
        """Restore a complete draft from values(), preserving the last commit.

        Every section key must be present. Only changed sections reload their
        nested state, so other sections keep their selection and page.
        """
        self._check_sections(values)
        self._check_sections(state)
        sections = []
        for slot in state.sections:
            section = self._sections[slot.key]
            value = values[slot.key]
            if section.current(slot) != value:
                slot = replace(slot, state=section.load(value))
            sections.append(slot)
        return replace(state, sections=tuple(sections))

    def committed_values(self, state: EditorState) -> EditorValues:
        """Return the last committed value of every section."""
        return MappingProxyType({slot.key: slot.committed for slot in state.sections})

    def dirty_sections(self, state: EditorState) -> frozenset[str]:
        """Return sections whose projected value differs from their commit snapshot."""
        return _Draft(self, state).dirty_sections

    def issues(self, state: EditorState, *, chrome: Chrome = default_chrome) -> tuple[FormIssue, ...]:
        """Return missing required answers, nested issues and aggregate commit violations."""
        return _Draft(self, state, chrome=chrome).issues

    def _replace_slot(self, state: EditorState, replacement: EditorSectionState) -> EditorState:
        """Replace one section slot without mutating editor state."""
        return replace(
            state,
            sections=tuple(replacement if slot.key == replacement.key else slot for slot in state.sections),
        )

    def _commit_changes(self, state: EditorState, *, previous: EditorSectionState | None = None) -> EditorState:
        """Record all valid changes on Save or after an immediate edit."""
        draft = _preparing_save.get()
        if draft is None or draft.machine is not self or draft.state is not state:
            draft = _Draft(self, state)
        # A restored draft can already be dirty when a nested picker changes page.
        if previous is not None and draft.values[previous.key] == self._sections[previous.key].current(previous):
            return state
        if draft.issues or not draft.dirty_sections:
            return state
        return replace(
            state,
            sections=tuple(
                replace(slot, committed=draft.values[slot.key]) if slot.key in draft.dirty_sections else slot
                for slot in state.sections
            ),
        )

    def _resolve_workspace(self, state: EditorState) -> EditorState:
        """Fall back to the overview if a restored workspace is no longer available."""
        if state.editing is not None:
            section = self._sections.get(state.editing)
            if section is None or section.machine is None or self._slot(state, state.editing) is None:
                return replace(state, editing=None)
        return state

    def _nested_action(
        self, state: EditorState, action: str
    ) -> tuple[EditorSection[Any, Any, RenderTargetT, ContextT], str] | None:
        """Resolve an encoded nested-machine action to its section."""
        nested = NestedAction.parse(action)
        if nested is None or nested.key != state.editing:
            return None
        section = self._sections.get(nested.key)
        return (section, nested.action) if section is not None and section.machine is not None else None

    def transition(
        self,
        state: EditorState,
        action: str,
        *,
        values: tuple[str, ...] = (),
        submitted: FormValues | None = None,
    ) -> EditorState:
        """Apply editor, form, or nested-machine input to immutable state."""
        state = self._resolve_workspace(state)
        if action == "back":
            return replace(state, editing=None)
        if state.editing is not None:
            nested = self._nested_action(state, action)
            if nested is None:
                return state
            section, nested_action = nested
            slot = self._slot(state, section.key)
            if slot is None or section.machine is None:
                return state
            updated = section.machine.transition(
                section.state_of(slot), nested_action, values=values, submitted=submitted
            )
            if updated is slot.state:
                return state
        elif action == "page":
            index = page_index(values)
            return replace(state, page=index) if index is not None else state
        elif action == "save" and self.commit is CommitMode.EXPLICIT:
            return self._commit_changes(state)
        elif (key := match_keyed_action(action, "edit")) is not None:
            section = self._sections.get(key)
            return replace(state, editing=key) if section is not None and section.machine is not None else state
        elif (key := match_keyed_action(action, "submit")) is not None and submitted is not None:
            section = self._sections.get(key)
            slot = self._slot(state, key)
            if section is None or section.form is None or slot is None:
                return state
            updated = section.load(submitted)
        else:
            return state
        changed = self._replace_slot(state, replace(slot, state=updated))
        if self.commit is CommitMode.IMMEDIATE:
            return self._commit_changes(changed, previous=slot if section.machine is not None else None)
        return changed

    def form_for(self, state: EditorState, action: str, *, chrome: Chrome = default_chrome) -> FormSpec[Any] | None:
        """Resolve a routed form using the same chrome as its route driver."""
        state = self._resolve_workspace(state)
        if state.editing is None and (key := match_keyed_action(action, "submit")) is not None:
            section = self._sections.get(key)
            slot = self._slot(state, key)
            if section is None or section.form is None or slot is None:
                return None
            return section.prefilled_form(section.current(slot))
        nested = self._nested_action(state, action)
        if nested is None:
            return None
        section, nested_action = nested
        slot = self._slot(state, section.key)
        machine = section.machine
        if slot is None or not isinstance(machine, FormPresentingMachine):
            return None
        if isinstance(machine, MultiChoice | CollectionEditor | Editor):
            return machine.form_for(section.state_of(slot), nested_action, chrome=chrome)
        return machine.form_for(section.state_of(slot), nested_action)

    @staticmethod
    def _committed_changes(previous: EditorState, state: EditorState) -> frozenset[str]:
        """Return section keys whose committed projection changed."""
        before = {slot.key: slot.committed for slot in previous.sections}
        return frozenset(slot.key for slot in state.sections if before.get(slot.key) != slot.committed)

    def render(
        self, state: EditorState, controls: MachineControls[RenderTargetT, ContextT]
    ) -> DocumentLike[RenderTargetT, ContextT]:
        """Render the section overview or active nested workspace."""
        if state.editing is not None:
            self._check_sections(state)
        view = EditorControls(self, self._resolve_workspace(state), controls, chrome=controls.chrome)
        return self.layout(view) if self.layout is not None else view.render()


@dataclass(frozen=True)
class _Draft[RenderTargetT: RenderTarget, ContextT]:
    """Project each section once for a single render or commit."""

    machine: Editor[RenderTargetT, ContextT]
    state: EditorState
    chrome: Chrome = dataclass_field(default=default_chrome, kw_only=True)

    @cached_property
    def values(self) -> EditorValues:
        return self.machine.values(self.state)

    @cached_property
    def dirty_sections(self) -> frozenset[str]:
        return frozenset(slot.key for slot in self.state.sections if self.values[slot.key] != slot.committed)

    def _section_issues(self, slot: EditorSectionState) -> Iterable[FormIssue]:
        section = self.machine._sections[slot.key]
        if section.form is not None:
            # Initial and restored answers may never have gone through a form.
            # Check presence without replaying validators on already parsed values.
            answers = self.values[slot.key]
            assert isinstance(answers, Mapping)
            for item in section.form.items:
                if not isinstance(item, FormField) or not item.requires_input:
                    continue
                value = answers.get(item.key)
                if isinstance(item, TextField) and item.strip and isinstance(value, str):
                    value = value.strip()
                elif isinstance(item, ChoiceField | MultiChoiceField):
                    value = item.format(value)
                if value is None or (isinstance(value, str | tuple | list) and not value):
                    yield FieldError(item, message=self.chrome.form_required)
        if section.issues is not None:
            yield from section.issues(section.state_of(slot))
        elif isinstance(section.machine, Editor):
            yield from section.machine.issues(section.state_of(slot), chrome=self.chrome)
        elif isinstance(section.machine, CollectionEditor | MultiChoice):
            for message in section.machine.errors(section.state_of(slot), chrome=self.chrome):
                yield FormError(message)

    @cached_property
    def _problems(self) -> tuple[tuple[TextLike | None, FormIssue], ...]:
        problems: list[tuple[TextLike | None, FormIssue]] = []
        for slot in self.state.sections:
            label = self.machine._sections[slot.key].label
            problems.extend((label, issue) for issue in self._section_issues(slot))
        if self.machine.validate is not None:
            problems.extend((None, issue) for issue in self.machine.validate(self.values))
        return tuple(problems)

    @cached_property
    def issues(self) -> tuple[FormIssue, ...]:
        return tuple(issue for _, issue in self._problems)


# Routed controls calculate the next state while building a button. Share
# the draft only for that call so a later mounted press validates fresh state.
_preparing_save: ContextVar[_Draft[Any, Any] | None] = ContextVar("editor_preparing_save", default=None)


@dataclass(frozen=True)
class EditorControls[RenderTargetT: RenderTarget = RenderTarget, ContextT = object](_Draft[RenderTargetT, ContextT]):
    """The draft and bound section controls for one editor render."""

    _driver: MachineControls[RenderTargetT, ContextT]

    def edit(self, key: str) -> Action[ContextT] | FormTrigger[ContextT]:
        """Open a nested workspace or submit the section's prefilled form."""
        section_key = MachineKeySegment(key)
        if self.state.editing is not None or section_key not in self.machine._sections:
            raise KeyError(key)
        control_key = f"{self.machine.key}.edit.{key}"
        section = self.machine._sections[section_key]
        if section.form is not None:
            form = section.prefilled_form(self.values[section_key])
            action = keyed_action("submit", section_key)
            return self._driver.form(form, action, key=control_key, label=self._driver.chrome.edit)
        return self._driver.action(
            self._driver.chrome.edit, keyed_action("edit", section_key), key=control_key, navigation=True
        )

    def back(self) -> Action[ContextT] | None:
        """Return to the overview when a nested section is open."""
        if self.state.editing is None:
            return None
        return self._driver.action(self._driver.chrome.back, "back", key=f"{self.machine.key}.back", navigation=True)

    def save(self) -> Action[ContextT] | None:
        """Offer Save for an explicit, dirty overview. Issues disable the action."""
        if self.state.editing is not None or self.machine.commit is CommitMode.IMMEDIATE or not self.dirty_sections:
            return None
        available = not self.issues
        with _preparing_save.set(self):
            return self._driver.action(
                self.machine.commit_label or self._driver.chrome.save,
                "save",
                key=f"{self.machine.key}.save",
                available=available,
            )

    @staticmethod
    def _error(section: TextLike | None, issue: FormIssue) -> Status:
        labels = [section] if section is not None else []
        if isinstance(issue, FieldError):
            labels.extend(item.label for item in issue.fields if item.label is not None)
        message = Text.join(" · ", labels) + ": " + issue.message if labels else issue.message
        return status(message, tone=Tone.DANGER)

    def render(
        self, *, footer: LayoutNode[RenderTargetT, ContextT] | None = None
    ) -> DocumentLike[RenderTargetT, ContextT]:
        """Render the editor, optionally replacing its Save or Back row."""
        editor = self.machine
        if self.state.editing is not None:
            section = editor._sections[self.state.editing]
            slot = editor._slot(self.state, section.key)
            assert section.machine is not None and slot is not None
            nested = Document.of(
                ScopedDriver(section.machine, self._driver, parent_key=editor.key, scope=section.key).render(
                    section.state_of(slot)
                )
            )
            if footer is None:
                footer = build_actions(self.back(), key=f"{editor.key}.workspace", overflow=ControlOverflow.WRAP)
            issues = section.issues(section.state_of(slot)) if section.issues is not None else ()
            workspace = stack(
                heading(editor.title),
                heading(section.label, level=3),
                *(self._error(None, issue) for issue in issues),
                *nested.children,
                footer,
            )
            return replace(nested, children=(workspace,))

        preview = (
            self._driver.content(normalize_content(editor.preview(self.values), name="Editor.preview"))
            if editor.preview is not None
            else ()
        )
        section_nodes = [
            stack(
                heading(section.label, level=3),
                paragraph(section.summary(self.values[section.key])),
                build_actions(self.edit(section.key), key=f"{editor.key}.section.{section.key}", overflow="menu"),
            ).unbreakable()
            for section in editor.sections
        ]
        if footer is None and (save := self.save()) is not None:
            footer = build_actions(save, key=f"{editor.key}.commit", overflow=ControlOverflow.WRAP)
        return stack(
            heading(editor.title),
            *preview,
            section_nodes[0]
            if len(section_nodes) == 1
            else self._driver.paged(
                paginated(*section_nodes, key=f"{editor.key}.sections"), "page", page=self.state.page
            ),
            status(self._driver.chrome.unsaved, tone=Tone.INFO) if self.dirty_sections else None,
            *(self._error(label, issue) for label, issue in self._problems),
            footer,
        )


__all__ = [
    "Editor",
    "EditorCommitHandler",
    "EditorControls",
    "EditorSection",
    "EditorSectionState",
    "EditorState",
    "EditorValues",
]
