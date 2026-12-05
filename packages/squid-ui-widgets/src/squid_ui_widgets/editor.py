"""Section-oriented editing over forms and nested pure machines."""

from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Any, Generic, TypeVar, cast

from squid_ui.authoring.semantic import (
    Action,
    Choice,
    Choices,
    ControlOverflow,
    Document,
    DocumentLike,
    Emphasis,
    FormTrigger,
    LayoutNode,
    RoutedAction,
    RoutedChoices,
    Tone,
)
from squid_ui.content.text import Text, TextLike
from squid_ui.factories import actions as build_actions
from squid_ui.factories import heading, paragraph, stack, status
from squid_ui.interactions.forms import Form, FormField, FormIssue, FormLike, FormSpec
from squid_ui.palette import Role
from squid_ui.target_types import RenderTarget
from squid_ui_widgets._actions import MachineKeySegment, NestedAction, keyed_action, match_keyed_action
from squid_ui_widgets._content import ContentLike, display_text, normalize_content, require_key
from squid_ui_widgets.commit import CommitMode
from squid_ui_widgets.drivers import (
    ComponentDriver,
    FormPresentingMachine,
    FormValues,
    MachineControls,
    StateMachine,
    TransitionEvent,
)

type EditorValues = FormValues
type EditorCommitHandler = Callable[[TransitionEvent[EditorState], EditorValues, frozenset[str]], Awaitable[None]]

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


def _formatted(value: object) -> str:
    """Format a scalar or sequence without exposing text dataclass reprs."""
    if isinstance(value, tuple | list):
        return ", ".join(display_text(item) for item in value)
    return display_text(value)


class EditorSection(Generic[StateT, ValueT, RenderTargetT, ContextT]):
    """Describe how one editor section turns interaction state into an application value.

    ``load`` builds state from a value; ``dump`` extracts the value to summarize or commit.
    A nested picker can therefore retain its current page without including that page in
    the edited value. Use ``from_form`` for a form or ``from_pattern`` for a nested machine.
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
        label = Text(label)
        self.key = MachineKeySegment(key, name="EditorSection.key")
        self.label = label
        self.initial = initial
        self.load = load
        self.dump = dump
        self.summary = summary
        self.machine = machine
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
                formatted = field.format(value.get(field.key))
                parts.append(f"{display_text(field.label)}: {_formatted(formatted)}")
            return " · ".join(parts)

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
    def from_pattern(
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

        Choose dump to expose the values this editor should commit, such as a nested
        picker's staged selections. Navigation-only state can remain outside that value.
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

    def committed(self, slot: EditorSectionState) -> EditorSectionState:
        """The slot with its current value recorded as committed."""
        return replace(slot, committed=self.current(slot))

    def form_prefill(self, state: StateT) -> FormValues:
        """Project a form section to string-keyed values, rejecting a mismatched adapter."""
        value = self.dump(state)
        if not isinstance(value, Mapping):
            message = f"Editor section {self.key!r} with a form must dump a mapping"
            raise TypeError(message)
        result: dict[str, object] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                message = f"Editor section {self.key!r} form value keys must be strings"
                raise TypeError(message)
            result[key] = item
        return result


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
        on_commit: EditorCommitHandler | None = None,
    ) -> ComponentDriver[EditorState, RenderTargetT, ContextT]:
        """Build an in-memory editor and dispatch each committed value change once."""
        state = self.initial_from(initial) if isinstance(initial, Mapping) else initial

        async def changed(event: TransitionEvent[EditorState]) -> None:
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

    def values(self, state: EditorState) -> EditorValues:
        """Project all current section states to their public values."""
        return MappingProxyType({slot.key: self._sections[slot.key].current(slot) for slot in state.sections})

    def committed_values(self, state: EditorState) -> EditorValues:
        """Return the last committed value of every section."""
        return MappingProxyType({slot.key: slot.committed for slot in state.sections})

    def dirty_sections(self, state: EditorState) -> frozenset[str]:
        """Return sections whose projected value differs from their commit snapshot."""
        return frozenset(
            slot.key for slot in state.sections if self._sections[slot.key].current(slot) != slot.committed
        )

    def issues(self, state: EditorState) -> tuple[FormIssue, ...]:
        """Return nested-section and aggregate commit violations."""
        issues: list[FormIssue] = []
        for slot in state.sections:
            section = self._sections[slot.key]
            if section.issues is not None:
                issues.extend(section.issues(section.state_of(slot)))
        if self.validate is not None:
            issues.extend(self.validate(self.values(state)))
        return tuple(issues)

    def _replace_slot(self, state: EditorState, replacement: EditorSectionState) -> EditorState:
        """Replace one section slot without mutating editor state."""
        return replace(
            state,
            sections=tuple(replacement if slot.key == replacement.key else slot for slot in state.sections),
        )

    def _commit_valid(self, state: EditorState) -> EditorState:
        """Commit valid dirty values when using immediate mode."""
        if self.commit is CommitMode.EXPLICIT or self.issues(state):
            return state
        dirty = self.dirty_sections(state)
        if not dirty:
            return state
        return replace(
            state,
            sections=tuple(
                self._sections[slot.key].committed(slot) if slot.key in dirty else slot for slot in state.sections
            ),
        )

    def _nested_action(self, action: str) -> tuple[EditorSection[Any, Any, RenderTargetT, ContextT], str] | None:
        """Resolve an encoded nested-machine action to its section."""
        nested = NestedAction.parse(action)
        if nested is None:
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
        if action == "back":
            return replace(state, editing=None)
        if action == "save" and self.commit is CommitMode.EXPLICIT:
            if self.issues(state):
                return state
            dirty = self.dirty_sections(state)
            if not dirty:
                return state
            return replace(
                state,
                sections=tuple(
                    self._sections[slot.key].committed(slot) if slot.key in dirty else slot for slot in state.sections
                ),
            )
        if (key := match_keyed_action(action, "edit")) is not None:
            section = self._sections.get(key)
            return replace(state, editing=key) if section is not None and section.machine is not None else state
        if (key := match_keyed_action(action, "submit")) is not None and submitted is not None:
            section = self._sections.get(key)
            slot = self._slot(state, key)
            if section is None or section.form is None or slot is None:
                return state
            changed = self._replace_slot(state, replace(slot, state=section.load(submitted)))
            return self._commit_valid(changed)
        nested = self._nested_action(action)
        if nested is None:
            return state
        section, nested_action = nested
        slot = self._slot(state, section.key)
        assert slot is not None and section.machine is not None
        nested_state = section.machine.transition(
            section.state_of(slot),
            nested_action,
            values=values,
            submitted=submitted,
        )
        changed = self._replace_slot(state, replace(slot, state=nested_state))
        return self._commit_valid(changed)

    def form_for(self, state: EditorState, action: str) -> FormSpec[Any] | None:
        """Resolve direct and nested routed form actions."""
        if (key := match_keyed_action(action, "submit")) is not None:
            section = self._sections.get(key)
            slot = self._slot(state, key)
            if section is None or section.form is None or slot is None:
                return None
            return section.form.with_prefill(section.form_prefill(section.state_of(slot)))
        nested = self._nested_action(action)
        if nested is None:
            return None
        section, nested_action = nested
        slot = self._slot(state, section.key)
        machine = section.machine
        if slot is None or not isinstance(machine, FormPresentingMachine):
            return None
        return machine.form_for(section.state_of(slot), nested_action)

    @staticmethod
    def _committed_changes(previous: EditorState, state: EditorState) -> frozenset[str]:
        """Return section keys whose committed projection changed."""
        before = {slot.key: slot.committed for slot in previous.sections}
        return frozenset(slot.key for slot in state.sections if before.get(slot.key) != slot.committed)

    def render(
        self, state: EditorState, controls: MachineControls[EditorState, RenderTargetT, ContextT]
    ) -> DocumentLike[RenderTargetT, ContextT]:
        """Render the section overview or active nested workspace."""
        if state.editing is not None:
            section = self._sections.get(state.editing)
            slot = self._slot(state, state.editing)
            if section is not None and section.machine is not None and slot is not None:
                nested = section.machine.render(
                    section.state_of(slot),
                    _NestedControls(controls, self.key, section.key, section.machine.key),
                )
                return stack(
                    heading(self.title),
                    heading(section.label, level=3),
                    *Document.of(nested).children,
                    build_actions(
                        controls.action(controls.chrome.back, "back", key=f"{self.key}.back"),
                        key=f"{self.key}.workspace",
                        overflow=ControlOverflow.WRAP,
                    ),
                )

        current_values = self.values(state)
        preview = (
            controls.content(normalize_content(self.preview(current_values), name="Editor.preview"))
            if self.preview is not None
            else ()
        )
        section_nodes = []
        for section in self.sections:
            slot = self._slot(state, section.key)
            assert slot is not None
            value = section.current(slot)
            if section.form is not None:
                edit = controls.form(
                    section.form.with_prefill(section.form_prefill(section.state_of(slot))),
                    keyed_action("submit", section.key),
                    key=f"{self.key}.{section.key}",
                    label=controls.chrome.edit,
                )
            else:
                edit = controls.action(
                    controls.chrome.edit,
                    keyed_action("edit", section.key),
                    key=f"{self.key}.{section.key}",
                )
            section_nodes.append(
                stack(
                    heading(section.label, level=3),
                    paragraph(section.summary(value)),
                    build_actions(edit, key=f"{self.key}.{section.key}.actions", overflow="menu"),
                )
            )

        issues = self.issues(state)
        dirty = self.dirty_sections(state)
        commit = (
            build_actions(
                controls.action(
                    self.commit_label or controls.chrome.save,
                    "save",
                    key=f"{self.key}.save",
                    available=not issues,
                ),
                key=f"{self.key}.commit",
                overflow=ControlOverflow.WRAP,
            )
            if self.commit is CommitMode.EXPLICIT and dirty
            else None
        )
        return stack(
            heading(self.title),
            *preview,
            *section_nodes,
            status(controls.chrome.unsaved, tone=Tone.INFO) if dirty else None,
            *(status(issue.message, tone=Tone.DANGER) for issue in issues),
            commit,
        )


class _NestedControls[ParentStateT, ChildStateT, RenderTargetT: RenderTarget, ContextT = object]:
    """Namespace child-machine controls through an Editor transition."""

    def __init__(
        self,
        parent: MachineControls[ParentStateT, RenderTargetT, ContextT],
        editor_key: str,
        section_key: MachineKeySegment,
        pattern_key: str,
    ) -> None:
        self.parent = parent
        self.editor_key = editor_key
        self.section_key = section_key
        self.pattern_key = pattern_key
        self.chrome = parent.chrome

    def _action(self, action: str) -> str:
        """Namespace a child action under its editor section."""
        return NestedAction(self.section_key, action).encode()

    def _key(self, key: str) -> str:
        """Namespace a child control key under its editor section."""
        key = key.removeprefix(f"{self.pattern_key}.")
        return f"{self.editor_key}.{self.section_key}.{key}"

    def content(
        self, content: Sequence[LayoutNode[RenderTargetT, ContextT]]
    ) -> tuple[LayoutNode[RenderTargetT, ContextT], ...]:
        """Delegate content validation without changing child identity."""
        return self.parent.content(content)

    def action(
        self,
        label: TextLike,
        action_name: str,
        *,
        key: str,
        tone: Tone | Role = Tone.NEUTRAL,
        emphasis: Emphasis = Emphasis.NORMAL,
        available: bool = True,
    ) -> Action[ContextT] | RoutedAction:
        """Delegate a child action through namespaced action and control keys."""
        return self.parent.action(
            label,
            self._action(action_name),
            key=self._key(key),
            tone=tone,
            emphasis=emphasis,
            available=available,
        )

    def choices(
        self,
        entries: Sequence[Choice],
        action_name: str,
        *,
        key: str,
        selected: tuple[str, ...],
        minimum: int,
        maximum: int,
        placeholder: TextLike | None = None,
        available: bool = True,
    ) -> Choices | RoutedChoices:
        """Delegate child choices through namespaced action and control keys."""
        return self.parent.choices(
            entries,
            self._action(action_name),
            key=self._key(key),
            selected=selected,
            minimum=minimum,
            maximum=maximum,
            placeholder=placeholder,
            available=available,
        )

    def paged_lines(
        self, lines: Sequence[TextLike], action_name: str, *, key: str, page: int, per: int
    ) -> tuple[LayoutNode[RenderTarget, ContextT], ...]:
        """Delegate child paging through namespaced action and control keys."""
        return self.parent.paged_lines(lines, self._action(action_name), key=self._key(key), page=page, per=per)

    def form(
        self,
        spec: FormLike[Any],
        action_name: str,
        *,
        key: str,
        label: TextLike,
        tone: Tone | Role = Tone.NEUTRAL,
        emphasis: Emphasis = Emphasis.NORMAL,
    ) -> FormTrigger[ContextT] | RoutedAction:
        """Delegate a child form through namespaced action and control keys."""
        return self.parent.form(
            spec,
            self._action(action_name),
            key=self._key(key),
            label=label,
            tone=tone,
            emphasis=emphasis,
        )


__all__ = [
    "Editor",
    "EditorCommitHandler",
    "EditorSection",
    "EditorSectionState",
    "EditorState",
    "EditorValues",
]
