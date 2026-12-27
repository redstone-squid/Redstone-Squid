"""Add, edit, remove, and reorder records through forms and selection controls."""

from collections.abc import Awaitable, Callable, Container, Iterable, Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from functools import cached_property
from inspect import isawaitable
from itertools import chain
from types import MappingProxyType
from typing import Any, Literal

from squid_ui.authoring.semantic import ControlOverflow, DocumentLike, Tone
from squid_ui.chrome import Chrome
from squid_ui.chrome import default as default_chrome
from squid_ui.content.text import Text, TextLike
from squid_ui.factories import actions as build_actions
from squid_ui.factories import choice, heading, paragraph, stack, status
from squid_ui.interactions.forms import Form, FormError, FormIssue, FormLike, FormSpec
from squid_ui.planning.identity import stable_fingerprint
from squid_ui_widgets._actions import MachineKeySegment, WindowSelection
from squid_ui_widgets._option_window import OptionWindow
from squid_ui_widgets.drivers import ComponentDriver, FormValues, MachineControls, TransitionEvent


@dataclass(frozen=True, slots=True)
class CollectionEntry:
    """One keyed form-value record in a collection."""

    key: str
    values: tuple[tuple[str, object], ...]

    def __post_init__(self) -> None:
        if not isinstance(self.key, str):
            message = "CollectionEditor entry keys must be strings"
            raise TypeError(message)
        if not self.key:
            message = "CollectionEditor entry keys must not be empty"
            raise ValueError(message)


class _Entries(tuple[CollectionEntry, ...]):
    """Share the validated key index across selection and page changes."""

    @cached_property
    def positions(self) -> dict[str, int]:
        positions: dict[str, int] = {}
        for index, entry in enumerate(self):
            if entry.key in positions:
                message = f"Duplicate CollectionEditor entry key: {entry.key!r}"
                raise ValueError(message)
            positions[entry.key] = index
        return positions


@dataclass(frozen=True, slots=True)
class CollectionState:
    """Ordered records, current selection, and visible page."""

    entries: tuple[CollectionEntry, ...] = ()
    selected: str | None = None
    page: int = 0
    # An outstanding edit must not overwrite newer values or a reused key.
    generation: int = 0
    source_revision: str | int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.entries, _Entries):
            object.__setattr__(self, "entries", _Entries(self.entries))
        # Reject ambiguous restored selections before rendering a picker.
        _ = self._positions

    @property
    def _positions(self) -> dict[str, int]:
        assert isinstance(self.entries, _Entries)
        return self.entries.positions

    @property
    def selected_index(self) -> int | None:
        """Locate the selected entry, if it is still present."""
        return self._positions.get(self.selected) if self.selected is not None else None

    def _revision(self, entries: tuple[CollectionEntry, ...], *context: int) -> str:
        # Row order matters, but field order can change on a JSON round trip.
        records = tuple((entry.key, dict(entry.values)) for entry in entries)
        return stable_fingerprint((self.generation, self.source_revision, context, records))

    @property
    def _entry_actions(self) -> dict[str, str]:
        index = self.selected_index
        revision = "unselected"
        if index is not None:
            # Reloading can reuse both the key and generation. A move also
            # depends on the record that will trade places with this one.
            nearby = self.entries[max(index - 1, 0) : index + 2]
            revision = self._revision(nearby, index, len(self.entries))
        return {verb: f"{verb}:{revision}" for verb in ("edit", "remove", "up", "down")}

    def entry_action(self, action: Literal["edit", "remove", "up", "down"]) -> str:
        """Bind an action to this selection, including across a frontend rebase."""
        return self._entry_actions[action]


type CollectionChangeHandler = Callable[[TransitionEvent[CollectionState], tuple[FormValues, ...]], Awaitable[None]]


class _Action(StrEnum):
    """Closed collection transition vocabulary."""

    SELECT = "select"
    ADD = "add"
    REMOVE = "remove"
    UP = "up"
    DOWN = "down"
    PREVIOUS = "page:previous"
    NEXT = "page:next"


class CollectionEditor:
    """Add, edit, remove, and reorder form-value records in local state.

    Identities are assigned on creation and retained through edits. The default numeric
    identity may be reused after deletion. For reloads from values(), base custom
    identities on unique, immutable fields. Edits preserve fields omitted by the form.
    The form pipeline must parse and validate submissions before transition.
    """

    def __init__(
        self,
        title: TextLike,
        *,
        key: str = "collection",
        create: FormLike[Any],
        edit: Callable[[FormValues], FormLike[Any]] | None = None,
        label: Callable[[FormValues], TextLike],
        identity: Callable[[FormValues], str] | None = None,
        minimum: int = 0,
        maximum: int | None = None,
        reorder: bool = True,
        window_size: int = 25,
    ) -> None:
        title = Text(title)
        if not key:
            message = "CollectionEditor.key must not be empty"
            raise ValueError(message)
        if minimum < 0 or (maximum is not None and maximum < minimum):
            message = "CollectionEditor bounds must satisfy 0 <= minimum <= maximum"
            raise ValueError(message)
        if not 1 <= window_size <= 25:
            message = "CollectionEditor.window_size must be between 1 and 25"
            raise ValueError(message)
        self.title = title
        self.key = key
        self.create = create.spec() if isinstance(create, Form) else create
        self.edit = edit
        self.label = label
        self.identity = identity
        self.minimum = minimum
        self.maximum = maximum
        self.reorder = reorder
        self.window_size = window_size

    @property
    def initial_state(self) -> CollectionState:
        """Return an empty collection state."""
        return CollectionState()

    @staticmethod
    def _mapping(entry: CollectionEntry) -> FormValues:
        """Expose an entry through a read-only mapping copy."""
        return MappingProxyType(dict(entry.values))

    def initial_from(
        self, entries: Iterable[FormValues], *, source_revision: str | int | None = None
    ) -> CollectionState:
        """Load immutable records with unique keys. Use errors to check cardinality.

        Pass a new source_revision when reloading opaque application values
        whose contents cannot be compared structurally.
        """
        collected: list[CollectionEntry] = []
        for index, values in enumerate(entries, start=1):
            copied = MappingProxyType(dict(values))
            key = self.identity(copied) if self.identity is not None else str(index)
            collected.append(CollectionEntry(key, tuple(copied.items())))
        return CollectionState(_Entries(collected), source_revision=source_revision)

    def build_component(
        self,
        *,
        initial: CollectionState | None = None,
        on_change: CollectionChangeHandler | None = None,
    ) -> ComponentDriver[CollectionState]:
        """Build a component shell that reports ordered value changes."""

        async def changed(event: TransitionEvent[CollectionState]) -> None:
            if on_change is None or event.state.entries == event.previous.entries:
                return
            await on_change(event, self.values(event.state))

        if initial is None:
            return ComponentDriver(self, on_change=changed)
        return ComponentDriver(self, initial=initial, on_change=changed)

    def values(self, state: CollectionState) -> tuple[FormValues, ...]:
        """Project state to its ordered public form-value mappings."""
        return tuple(self._mapping(entry) for entry in state.entries)

    def errors(self, state: CollectionState, *, chrome: Chrome = default_chrome) -> tuple[TextLike, ...]:
        """Return collection-bound violations for `state`."""
        errors: list[TextLike] = []
        minimum, maximum = self.minimum, self.maximum
        if len(state.entries) < minimum:
            errors.append(chrome.collection_too_few(minimum))
        if maximum is not None and len(state.entries) > maximum:
            errors.append(chrome.collection_too_many(maximum))
        return tuple(errors)

    @staticmethod
    def _mint(used: Container[str]) -> str:
        """Choose the first unused numeric identity."""
        ordinal = 1
        while str(ordinal) in used:
            ordinal += 1
        return str(ordinal)

    def _window(self, state: CollectionState, page: int | None = None) -> OptionWindow[CollectionEntry]:
        page, pages = OptionWindow.bounds(len(state.entries), state.page if page is None else page, self.window_size)
        start = page * self.window_size
        visible = state.entries[start : start + self.window_size]
        # Only displayed records can be selected. A reload can reuse their keys.
        revision = state._revision(visible, self.window_size)
        return OptionWindow(visible, page, pages, revision)

    def selection_action(self, state: CollectionState) -> str:
        """Bind a custom picker to the displayed page and its current entries."""
        return self._window(state).selection_action(MachineKeySegment("entries"))

    def transition(
        self,
        state: CollectionState,
        action: str,
        *,
        values: tuple[str, ...] = (),
        submitted: FormValues | None = None,
    ) -> CollectionState:
        """Apply an action. Bind row operations with state.entry_action before dispatch."""
        scope = WindowSelection.parse(action)
        if action == _Action.SELECT or scope is not None:
            window = self._window(state, None if scope is None else scope.page)
            if scope is not None:
                if scope.group != "entries" or not window.matches(scope):
                    return state
                if not values and state.selected not in window.keys:
                    return state
            if values and (len(values) != 1 or values[0] not in window.keys):
                return state
            return replace(state, selected=values[0] if values else None)
        if action == _Action.ADD and submitted is not None:
            if self.maximum is not None and len(state.entries) >= self.maximum:
                return state
            copied = MappingProxyType(dict(submitted))
            used = state._positions
            key = self.identity(copied) if self.identity is not None else self._mint(used)
            if key == "":
                return state
            entry = CollectionEntry(key, tuple(copied.items()))
            if key in used:
                return state
            return replace(
                state,
                entries=_Entries(chain(state.entries, (entry,))),
                selected=key,
                page=len(state.entries) // self.window_size,
            )
        if action in {_Action.PREVIOUS, _Action.NEXT}:
            delta = -1 if action == _Action.PREVIOUS else 1
            page, pages = OptionWindow.bounds(len(state.entries), state.page, self.window_size)
            return replace(state, page=max(0, min(page + delta, pages - 1)))
        selected_index = state.selected_index
        verb, scoped, _ = action.partition(":")
        if not scoped or selected_index is None or action != state._entry_actions.get(verb):
            return state
        if verb == "edit" and submitted is not None:
            entries = list(state.entries)
            current = entries[selected_index]
            merged = dict(current.values)
            merged.update(submitted)
            entries[selected_index] = replace(current, values=tuple(merged.items()))
            return replace(state, entries=_Entries(entries), generation=state.generation + 1)
        if verb == _Action.REMOVE and len(state.entries) > self.minimum:
            entries = list(state.entries)
            del entries[selected_index]
            page, _ = OptionWindow.bounds(len(entries), state.page, self.window_size)
            return replace(state, entries=_Entries(entries), selected=None, page=page, generation=state.generation + 1)
        if verb in {_Action.UP, _Action.DOWN} and self.reorder:
            target = selected_index + (-1 if verb == _Action.UP else 1)
            if not 0 <= target < len(state.entries):
                return state
            entries = list(state.entries)
            entries[selected_index], entries[target] = entries[target], entries[selected_index]
            return replace(state, entries=_Entries(entries), page=target // self.window_size)
        return state

    def form_for(self, state: CollectionState, action: str, *, chrome: Chrome = default_chrome) -> FormSpec[Any] | None:
        """Return the create or edit form available for `action`."""
        if action == _Action.ADD:
            if self.maximum is not None and len(state.entries) >= self.maximum:
                return None
            return self._create_form(state, chrome)
        index = state.selected_index
        if index is None or action != state.entry_action("edit"):
            return None
        return self._edit_form(state.entries[index])

    def _create_form(self, state: CollectionState, chrome: Chrome) -> FormSpec[Any]:
        """Reject a new entry whose identity is empty or already used."""
        identity, validator = self.identity, self.create.validator
        if identity is None:
            return self.create

        async def validate(values: Mapping[str, object]) -> Iterable[FormIssue]:
            if validator is not None:
                validated = validator(values)
                issues = tuple(await validated if isawaitable(validated) else validated)
                if issues:
                    return issues
            key = identity(values)
            if key == "":
                return (FormError(chrome.collection_incomplete),)
            return (FormError(chrome.collection_duplicate),) if key in state._positions else ()

        return replace(self.create, validator=validate)

    def _edit_form(self, entry: CollectionEntry) -> FormSpec[Any]:
        values = self._mapping(entry)
        if self.edit is None:
            return self.create.with_prefill(values)
        form = self.edit(values)
        return form.spec() if isinstance(form, Form) else form

    def render(self, state: CollectionState, controls: MachineControls) -> DocumentLike:
        """Render the visible window and record actions."""
        window = self._window(state)
        selected_index = state.selected_index
        visible = (state.selected,) if state.selected is not None and state.selected in window.keys else ()
        off_page = (
            paragraph(self.label(self._mapping(state.entries[selected_index])))
            if selected_index is not None and not visible
            else None
        )
        picker = (
            controls.choices(
                tuple(choice(self.label(self._mapping(entry)), key=entry.key) for entry in window.choices),
                window.selection_action(MachineKeySegment("entries")),
                key=f"{self.key}.select",
                selected=visible,
                minimum=0,
                maximum=1,
                placeholder=self.title,
            )
            if window.choices
            else None
        )
        add_form = self.form_for(state, _Action.ADD, chrome=controls.chrome)
        bound = state._entry_actions
        edit_action = bound["edit"]
        edit_form = self._edit_form(state.entries[selected_index]) if selected_index is not None else None
        add = (
            controls.form(add_form, _Action.ADD.value, key=f"{self.key}.add", label=controls.chrome.add)
            if add_form is not None
            else controls.action(controls.chrome.add, _Action.ADD.value, key=f"{self.key}.add", available=False)
        )
        edit = bool(state.entries) and (
            controls.form(edit_form, edit_action, key=f"{self.key}.{edit_action}", label=controls.chrome.edit)
            if edit_form is not None
            else controls.action(controls.chrome.edit, edit_action, key=f"{self.key}.edit", available=False)
        )
        reorder = self.reorder and len(state.entries) > 1
        remove, up, down = bound["remove"], bound["up"], bound["down"]
        actions = build_actions(
            add,
            edit,
            bool(state.entries)
            and controls.action(
                controls.chrome.remove,
                remove,
                key=f"{self.key}.{remove}",
                tone=Tone.DANGER,
                available=selected_index is not None and len(state.entries) > self.minimum,
            ),
            reorder
            and controls.action(
                controls.chrome.move_up,
                up,
                key=f"{self.key}.{up}",
                available=selected_index is not None and selected_index > 0,
            ),
            reorder
            and controls.action(
                controls.chrome.move_down,
                down,
                key=f"{self.key}.{down}",
                available=selected_index is not None and selected_index < len(state.entries) - 1,
            ),
            key=f"{self.key}.entry-actions",
            overflow=ControlOverflow.WRAP,
        )
        return stack(
            heading(self.title),
            *(status(message, tone=Tone.DANGER) for message in self.errors(state, chrome=controls.chrome)),
            picker,
            *window.navigation(controls, self.key, previous=_Action.PREVIOUS.value, next=_Action.NEXT.value),
            off_page,
            actions,
        )
