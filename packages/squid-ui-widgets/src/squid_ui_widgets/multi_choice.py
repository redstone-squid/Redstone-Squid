"""Paged multi-selection with explicit staging and commit semantics."""

from collections import defaultdict
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, replace
from typing import Any

from squid_ui.authoring.semantic import Choice, ControlOverflow, DocumentLike, Tone, fallback
from squid_ui.chrome import Chrome
from squid_ui.chrome import default as default_chrome
from squid_ui.content.text import Text, TextLike
from squid_ui.factories import actions as build_actions
from squid_ui.factories import heading, paginated, paragraph, stack, status
from squid_ui.interactions.choices import SelectionWindow
from squid_ui.interactions.forms import ChoiceOption, FormSpec, MultiChoiceField
from squid_ui_widgets._actions import (
    MachineKeySegment,
    PageAction,
    PageDirection,
    WindowSelection,
    match_keyed_action,
    page_index,
)
from squid_ui_widgets._content import require_key
from squid_ui_widgets._option_window import OptionPages
from squid_ui_widgets.commit import CommitMode
from squid_ui_widgets.drivers import ComponentDriver, FormValues, MachineControls, TransitionEvent


@dataclass(frozen=True, slots=True)
class MultiChoiceGroup:
    """One labelled option group and the groups it excludes."""

    key: MachineKeySegment
    label: TextLike
    choices: tuple[Choice, ...]
    exclusive_with: tuple[MachineKeySegment, ...] = ()

    def __init__(
        self,
        key: str,
        label: TextLike,
        choices: Iterable[Choice],
        *,
        exclusive_with: Iterable[str] = (),
    ) -> None:
        label = Text(label)
        key = MachineKeySegment(key, name="MultiChoiceGroup.key")
        entries = tuple(choices)
        keys = [entry.key for entry in entries]
        if not entries:
            message = f"MultiChoiceGroup {key!r} needs at least one choice"
            raise ValueError(message)
        if not all(keys) or len(set(keys)) != len(keys):
            message = f"MultiChoiceGroup {key!r} choice keys must be nonempty and unique: {keys!r}"
            raise ValueError(message)
        object.__setattr__(self, "key", key)
        object.__setattr__(self, "label", label)
        object.__setattr__(self, "choices", entries)
        object.__setattr__(
            self,
            "exclusive_with",
            tuple(MachineKeySegment(rival, name="MultiChoiceGroup.exclusive_with") for rival in exclusive_with),
        )


@dataclass(frozen=True, slots=True)
class MultiChoiceState:
    """Selections, each group's option page, and the page of visible groups."""

    staged: tuple[str, ...] = ()
    committed: tuple[str, ...] = ()
    pages: tuple[tuple[MachineKeySegment, int], ...] = ()
    page: int = 0

    def __post_init__(self) -> None:
        if len(set(self.staged)) != len(self.staged) or len(set(self.committed)) != len(self.committed):
            message = "MultiChoice selections must contain distinct keys"
            raise ValueError(message)


type MultiChoiceCommitHandler = Callable[[TransitionEvent[MultiChoiceState], tuple[str, ...]], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class _PickerSelection:
    """The visible picks and limits shared by one rendered picker and its submission."""

    window: SelectionWindow
    selected: tuple[str, ...]
    maximum: int


class MultiChoice:
    """Pick across grouped pages with explicit or immediate local commits.

    ``staged`` holds the current selection; ``committed`` holds the last accepted selection.
    EXPLICIT mode waits for Apply, while IMMEDIATE accepts each valid change. A pick
    replaces the current window and clears exclusive rivals. With maximum one, it
    replaces the previous pick on any page. Groups open at their first available
    pick. Unavailable picks stay staged until the reader removes them.

    ``build_component(on_commit=...)`` notifies the host when committed values change.
    That callback owns persistence; the machine itself performs no durable write.
    """

    def __init__(
        self,
        title: TextLike,
        groups: Iterable[MultiChoiceGroup],
        *,
        key: str = "choices",
        committed: Iterable[str] = (),
        minimum: int = 0,
        maximum: int | None = None,
        window_size: int = 25,
        commit: CommitMode = CommitMode.EXPLICIT,
    ) -> None:
        title = Text(title)
        self.key = require_key(key, name="MultiChoice.key")
        self.title = title
        self.groups = tuple(groups)
        if not self.groups:
            message = "MultiChoice needs at least one group"
            raise ValueError(message)
        self._rivals = {group.key: set(group.exclusive_with) for group in self.groups}
        if len(self._rivals) != len(self.groups):
            message = f"MultiChoice group keys must be unique: {[group.key for group in self.groups]!r}"
            raise ValueError(message)
        self._choices = tuple(entry for group in self.groups for entry in group.choices)
        self._position = {entry.key: index for index, entry in enumerate(self._choices)}
        if len(self._position) != len(self._choices):
            message = "MultiChoice choice keys must be unique across groups"
            raise ValueError(message)
        unknown_rivals = {rival for group in self.groups for rival in group.exclusive_with if rival not in self._rivals}
        if unknown_rivals:
            message = f"MultiChoice exclusivity names unknown groups: {sorted(unknown_rivals)!r}"
            raise ValueError(message)
        for group in self.groups:
            if group.key in group.exclusive_with:
                message = f"MultiChoice group {group.key!r} cannot exclude itself"
                raise ValueError(message)
            for rival in group.exclusive_with:
                self._rivals[rival].add(group.key)
        if minimum < 0:
            message = "MultiChoice.minimum must not be negative"
            raise ValueError(message)
        if maximum is not None and maximum < max(1, minimum):
            message = "MultiChoice.maximum must be positive and at least minimum"
            raise ValueError(message)
        if window_size < 1 or window_size > 25:
            message = "MultiChoice.window_size must be between 1 and 25"
            raise ValueError(message)
        self._window_size = window_size
        self.commit = commit
        self._options = {
            group.key: OptionPages(tuple(entry for entry in group.choices if entry.available), window_size)
            for group in self.groups
        }
        self._available = {entry.key: entry for options in self._options.values() for entry in options.available}
        self._group_for = {entry.key: group.key for group in self.groups for entry in group.choices}
        if minimum > len(self._available):
            message = "MultiChoice.minimum exceeds the number of available options"
            raise ValueError(message)
        if minimum > 1 and self._capacity_bound(minimum) < minimum:
            message = "MultiChoice.minimum cannot be met with these exclusive groups"
            raise ValueError(message)
        self.minimum = minimum
        self.maximum = len(self._choices) if maximum is None else maximum
        self._initial_state = self.initial_from(committed)
        unknown = set(self._initial_state.committed) - self._position.keys()
        if unknown:
            message = f"MultiChoice committed values are unknown: {sorted(unknown)!r}"
            raise ValueError(message)

    def _capacity_bound(self, minimum: int) -> int:
        """Bound feasible picks without searching all compatible group subsets."""
        # A group cannot participate if excluding its rivals leaves too few picks.
        spare = len(self._available) - minimum
        sizes = {
            key: len(options.available)
            for key, options in self._options.items()
            if options.available and sum(len(self._options[rival].available) for rival in self._rivals[key]) <= spare
        }
        # Every rival pair loses at least the smaller group's choices. Count
        # disjoint pairs once, and separately count all pairs for dense groups
        # and odd cycles. Each lost choice pays for at most its group's degree.
        paired: set[MachineKeySegment] = set()
        disjoint_loss = total_loss = 0
        max_degree = 1
        for group in self.groups:
            key = group.key
            if key not in sizes:
                continue
            rivals = self._rivals[key] & sizes.keys()
            max_degree = max(max_degree, len(rivals))
            total_loss += sum(min(sizes[key], sizes[rival]) for rival in rivals if key < rival)
            if key in paired:
                continue
            for rival in group.exclusive_with:
                if rival in sizes and rival not in paired:
                    disjoint_loss += min(sizes[key], sizes[rival])
                    paired.update((key, rival))
                    break
        shared_loss = (total_loss + max_degree - 1) // max_degree
        return sum(sizes.values()) - max(disjoint_loss, shared_loss)

    @property
    def initial_state(self) -> MultiChoiceState:
        """Return unique initial selections in declaration order.

        Cardinality and exclusivity are checked by errors, not during initialization.
        """
        return self._initial_state

    def initial_from(self, committed: Iterable[str]) -> MultiChoiceState:
        """Restore saved picks, opening each group at its first editable pick.

        Unlike a declaration, saved data can refer to removed options. Keep
        those picks until the reader explicitly removes them.
        """
        initial = self._ordered(committed)
        return MultiChoiceState(initial, initial, self._selection_pages(initial))

    def build_component(
        self,
        *,
        initial: MultiChoiceState | None = None,
        on_commit: MultiChoiceCommitHandler | None = None,
    ) -> ComponentDriver[MultiChoiceState]:
        """Build an in-memory panel and notify when its committed tuple changes."""

        async def changed(event: TransitionEvent[MultiChoiceState]) -> None:
            if on_commit is not None and event.state.committed != event.previous.committed:
                await on_commit(event, event.state.committed)

        if initial is None:
            return ComponentDriver(self, on_change=changed)
        return ComponentDriver(self, initial=initial, on_change=changed)

    def _ordered(self, selected: Iterable[str]) -> tuple[str, ...]:
        """Order known selections by declaration and unknown ones stably."""
        end = len(self._choices)
        return tuple(sorted(set(selected), key=lambda key: (self._position.get(key, end), key)))

    def _selection_pages(
        self, staged: tuple[str, ...], previous: MultiChoiceState | None = None
    ) -> tuple[tuple[MachineKeySegment, int], ...]:
        """Reveal off-screen picks after a whole-panel selection change."""
        selected = set(staged)
        pages = {} if previous is None else dict(previous.pages)
        changed = selected if previous is None else selected.symmetric_difference(previous.staged)
        for key in {self._group_for[pick] for pick in changed if pick in self._available}:
            options = self._options[key]
            if len(options.available) <= self.window_size:
                continue
            if previous is not None and options.window(pages.get(key, 0)).keys & selected:
                continue
            for index, choice in enumerate(options.available):
                if choice.key in selected:
                    pages[key] = index // self.window_size
                    break
        return tuple(sorted((key, page) for key, page in pages.items() if page))

    @property
    def window_size(self) -> int:
        """Maximum number of available choices in one group picker."""
        return self._window_size

    def errors(self, state: MultiChoiceState, *, chrome: Chrome = default_chrome) -> tuple[TextLike, ...]:
        """Return every commit-blocking violation for the staged set."""
        errors: list[TextLike] = []
        count = len(state.staged)
        minimum, maximum = self.minimum, self.maximum
        if count < minimum:
            errors.append(chrome.multi_choice_too_few(minimum))
        if count > maximum:
            errors.append(chrome.multi_choice_too_many(maximum))
        if any(key not in self._available for key in state.staged):
            errors.append(chrome.multi_choice_unavailable)
        selected_groups = {self._group_for[key] for key in state.staged if key in self._group_for}
        for group in self.groups:
            if group.key in selected_groups and self._rivals[group.key] & selected_groups:
                group_label = group.label
                errors.append(chrome.multi_choice_exclusive(group_label))
                break
        return tuple(errors)

    def _staged_by_group(self, state: MultiChoiceState) -> dict[MachineKeySegment | None, list[str]]:
        """Index all staged keys once. Unavailable picks belong to no editable group."""
        groups: dict[MachineKeySegment | None, list[str]] = defaultdict(list)
        for key in state.staged:
            groups[self._group_for[key] if key in self._available else None].append(key)
        return groups

    def _picker_selection(
        self,
        state: MultiChoiceState,
        groups: dict[MachineKeySegment | None, list[str]],
        group_key: MachineKeySegment,
        visible: frozenset[str],
    ) -> _PickerSelection:
        """Reserve capacity for picks a nonempty selection here would keep."""
        selected = tuple(key for key in groups.get(group_key, ()) if key in visible)
        if self.maximum == 1:
            retained = len(groups.get(None, ()))
        else:
            cleared = sum(len(groups.get(rival, ())) for rival in self._rivals[group_key])
            retained = len(state.staged) - cleared - len(selected)
        # Keep overfull selections editable so a reader can remove picks.
        allowance = min(len(visible), self.maximum - retained)
        return _PickerSelection(SelectionWindow(visible), selected, max(allowance, len(selected)))

    def transition(
        self,
        state: MultiChoiceState,
        action: str,
        *,
        values: tuple[str, ...] = (),
        submitted: FormValues | None = None,
    ) -> MultiChoiceState:
        """Apply staged selection, paging, modal, or commit input."""
        if action == "remove_unavailable":
            staged = tuple(key for key in state.staged if key in self._available)
            if staged == state.staged:
                return state
            return self._commit_valid(replace(state, staged=staged))
        if action == "apply" and self.commit is CommitMode.EXPLICIT:
            return state if self.errors(state) else replace(state, committed=state.staged)
        if action == "modal" and submitted is not None:
            bounds = self._modal_bounds(state)
            if bounds is None:
                return state
            raw = submitted.get("selection", ())
            # Modal submissions arrive untyped; option keys are strings, and this mirrors how
            # `MultiChoiceField.parse` coerces the same payload.
            values = (
                tuple(str(item) for item in raw)
                if isinstance(raw, list | tuple)
                else (() if raw is None else (str(raw),))
            )
            merged = SelectionWindow(frozenset(self._available)).replace(state.staged, values)
            if merged is None or not bounds[0] <= len(values) <= bounds[1]:
                return state
            staged = self._ordered(merged)
            return self._commit_valid(replace(state, staged=staged, pages=self._selection_pages(staged, state)))
        if action == "page":
            index = page_index(values)
            return replace(state, page=index) if index is not None else state
        if page_action := PageAction.parse(action):
            options = self._options.get(page_action.key)
            if options is None:
                return state
            pages = dict(state.pages)
            window = options.window(pages.get(page_action.key, 0))
            index = min(window.pages - 1, max(0, window.page + page_action.direction.delta))
            if index:
                pages[page_action.key] = index
            else:
                pages.pop(page_action.key, None)
            return replace(state, pages=tuple(sorted(pages.items())))
        # Direct machine callers may still select the current window. Rendered controls
        # always bind a page and revision so delayed input cannot replace another page.
        group_key = match_keyed_action(action, "select")
        scope = WindowSelection.parse(action)
        if scope is not None:
            group_key = scope.group
        if group_key is None:
            return state
        options = self._options.get(group_key)
        if options is None:
            return state
        window = options.window(scope.page if scope else dict(state.pages).get(group_key, 0))
        if scope is not None and not window.matches(scope):
            return state
        groups = self._staged_by_group(state)
        selection = self._picker_selection(state, groups, group_key, window.keys)
        if not selection.maximum or len(values) > selection.maximum:
            return state
        previous = state.staged
        if values and self.maximum == 1:
            previous = tuple(groups.get(None, ()))
        elif values and (rivals := self._rivals[group_key]):
            previous = tuple(key for group, picks in groups.items() if group not in rivals for key in picks)
        staged = selection.window.replace(previous, values)
        if staged is None:
            return state
        return self._commit_valid(replace(state, staged=self._ordered(staged)))

    def _commit_valid(self, state: MultiChoiceState) -> MultiChoiceState:
        """Commit valid staged values when using immediate mode."""
        if self.commit is CommitMode.EXPLICIT or self.errors(state):
            return state
        return replace(state, committed=state.staged)

    def _summary(self, state: MultiChoiceState, chrome: Chrome) -> Text:
        """Repeat at most one window of selected labels above every page."""
        summary = Text(chrome.multi_choice_selected(len(state.staged)))
        if len(state.staged) > self.window_size:
            return summary
        labels = [self._choices[self._position[key]].label for key in state.staged if key in self._position]
        return summary + " · " + Text.join(", ", labels) if labels else summary

    def _modal_bounds(self, state: MultiChoiceState) -> tuple[int, int] | None:
        """Reserve room for picks that the modal cannot change."""
        if len(state.staged) > self.maximum or not 1 <= len(self._available) <= 25:
            return None
        minimum, maximum = SelectionWindow(frozenset(self._available)).bounds(state.staged, self.minimum, self.maximum)
        return (minimum, maximum) if maximum >= max(1, minimum) else None

    def form_for(
        self, state: MultiChoiceState, action: str, *, chrome: Chrome = default_chrome
    ) -> FormSpec[Any] | None:
        """Resolve the routed modal action to its small-panel form schema."""
        if action != "modal" or (bounds := self._modal_bounds(state)) is None:
            return None
        minimum, maximum = bounds
        return FormSpec(
            chrome.multi_choice_select_options,
            (
                MultiChoiceField[str, Any](
                    key="selection",
                    label=chrome.multi_choice_options,
                    required=minimum > 0,
                    options=tuple(
                        ChoiceOption(
                            key,
                            choice.label,
                            key,
                            choice.description,
                        )
                        for key, choice in self._available.items()
                    ),
                    minimum=minimum,
                    maximum=maximum,
                ),
            ),
            prefill={"selection": tuple(key for key in state.staged if key in self._available)},
        )

    def render(self, state: MultiChoiceState, controls: MachineControls) -> DocumentLike:
        """Render grouped windows, errors, and the commit control."""
        group_nodes = []
        groups = self._staged_by_group(state)
        pages = dict(state.pages)
        for group in self.groups:
            window = self._options[group.key].window(pages.get(group.key, 0))
            picks = self._picker_selection(state, groups, group.key, window.keys)
            picker = (
                controls.choices(
                    window.choices,
                    window.selection_action(group.key),
                    key=f"{self.key}.{group.key}.select",
                    selected=picks.selected,
                    minimum=0,
                    maximum=picks.maximum,
                    placeholder=controls.chrome.multi_choice_select_options,
                )
                if picks.maximum
                else status(
                    controls.chrome.multi_choice_limit if window.choices else controls.chrome.multi_choice_empty,
                    tone=Tone.INFO,
                )
            )
            group_nodes.append(
                stack(
                    heading(group.label, level=3),
                    picker,
                    *window.navigation(
                        controls,
                        f"{self.key}.{group.key}",
                        previous=PageAction(group.key, PageDirection.PREVIOUS).encode(),
                        next=PageAction(group.key, PageDirection.NEXT).encode(),
                    ),
                ).unbreakable()
            )

        direct = (
            group_nodes[0]
            if len(group_nodes) == 1
            else controls.paged(paginated(*group_nodes, key=f"{self.key}.groups"), "page", page=state.page)
        )
        if (modal := self.form_for(state, "modal", chrome=controls.chrome)) is not None:
            # fallback needs layout nodes, so wrap the form control in a container.
            trigger = controls.form(
                modal,
                "modal",
                key=f"{self.key}.modal",
                label=controls.chrome.multi_choice_select_options,
            )
            selection = fallback(direct, build_actions(trigger, key=f"{self.key}.modal-action", overflow="menu"))
        else:
            selection = direct
        errors = self.errors(state, chrome=controls.chrome)
        return stack(
            heading(self.title),
            paragraph(self._summary(state, controls.chrome)),
            *(status(message, tone=Tone.DANGER) for message in errors),
            build_actions(
                controls.action(
                    controls.chrome.multi_choice_remove_unavailable,
                    "remove_unavailable",
                    key=f"{self.key}.remove_unavailable",
                ),
                key=f"{self.key}.correction",
                overflow=ControlOverflow.WRAP,
            )
            if None in groups
            else None,
            selection,
            build_actions(
                controls.action(
                    controls.chrome.apply,
                    "apply",
                    key=f"{self.key}.apply",
                    available=not errors and state.staged != state.committed,
                ),
                key=f"{self.key}.commit",
                overflow=ControlOverflow.WRAP,
            )
            if self.commit is CommitMode.EXPLICIT
            else None,
        )
