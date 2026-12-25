"""Build actions, forms, selection controls, and their ownership bindings."""

from collections.abc import Callable, Iterable, Mapping
from typing import TYPE_CHECKING, Literal, cast, overload

from squid_i18n import Text, TextLike
from squid_ui.authoring.semantic import (
    Action,
    ActionGroup,
    ActionRow,
    Actions,
    Choice,
    ChoiceRow,
    Choices,
    Controlled,
    ControlOverflow,
    Download,
    Emphasis,
    EntityChoice,
    EntityPicker,
    Flexibility,
    FormTrigger,
    Link,
    MoreGroup,
    Navigation,
    NavigationDisplay,
    NavOption,
    Press,
    RoutedAction,
    RoutedChoices,
    Toggle,
    Tone,
)
from squid_ui.chrome import Chrome
from squid_ui.chrome import default as default_chrome
from squid_ui.content.assets import FileInput, file
from squid_ui.content.emoji import EmojiLike, normalize_emoji
from squid_ui.content.entity import ConversationType, EntityRef, EntityType
from squid_ui.factories._inputs import Conditional, _collect
from squid_ui.interactions import (
    ActionMode,
    BusySpec,
    ChoiceEvent,
    EntityEvent,
    NavigateEvent,
    PressEvent,
    ScaleEvent,
    SubmitEvent,
    ToggleEvent,
)
from squid_ui.interactions.commands import Command, CommandLike, CommandPolicy
from squid_ui.interactions.forms import FormLike, FormSpec
from squid_ui.interactions.guards import Guard
from squid_ui.interactions.history import HistoryControls
from squid_ui.interactions.ownership import layout_owner
from squid_ui.palette import Role
from squid_ui.planning.interaction_handlers import PickScalePoint
from squid_ui.routing import RouteRef

if TYPE_CHECKING:
    from squid_ui.runtime.histories import History, HistoryRecorder


def form_trigger[ContextT](
    label: TextLike,
    spec: FormLike[ContextT],
    *,
    key: str,
    on_submit: CommandLike[SubmitEvent[ContextT]] | None = None,
    mode: ActionMode | None = None,
    tone: Tone | Role = Tone.NEUTRAL,
    emphasis: Emphasis = Emphasis.NORMAL,
    guard: Guard | None = None,
    record: HistoryRecorder | None = None,
    available: bool = True,
    emoji: EmojiLike | None = None,
) -> FormTrigger[ContextT]:
    """Show a control such as “Edit details” that opens the form when pressed.

    ``guard`` gates the press that opens the form; the submission that follows completes an
    already-admitted press and is not checked again. Pass a history to ``record`` to use
    the trigger label, or a ``Recording`` to name the edit separately.
    """
    label = Text(label)
    if isinstance(on_submit, Command):
        policy = on_submit.policy
        if policy.guard is not None or policy.busy is not None:
            msg = "submit commands cannot guard or repaint the opening press"
            raise ValueError(msg)
        if mode is not None or record is not None:
            msg = "set mode and recording on the submit command"
            raise ValueError(msg)
        mode = policy.mode
        on_submit = on_submit.handler
    resolved = FormSpec.of(spec, on_submit=on_submit, mode=mode)
    if record is not None and resolved.mode is ActionMode.PARALLEL_READ:
        message = "a parallel-read form submission changes nothing, so it has nothing to record"
        raise ValueError(message)
    return FormTrigger(
        key, label, resolved, tone, emphasis, guard, record, available=available, emoji=normalize_emoji(emoji)
    )


@overload
def action[ContextT = object](
    label: TextLike,
    destination: CommandLike[PressEvent[ContextT]],
    *,
    key: str,
    tone: Tone | Role = Tone.NEUTRAL,
    emphasis: Emphasis = Emphasis.NORMAL,
    available: bool = True,
    allow_grouping: bool | None = None,
    mode: ActionMode | None = None,
    guard: Guard | None = None,
    busy: BusySpec | None = None,
    record: HistoryRecorder | None = None,
    emoji: EmojiLike | None = None,
) -> Action[ContextT]: ...


@overload
def action(
    label: TextLike,
    destination: RouteRef,
    *,
    key: str,
    tone: Tone | Role = Tone.NEUTRAL,
    emphasis: Emphasis = Emphasis.NORMAL,
    available: bool = True,
    emoji: EmojiLike | None = None,
) -> Action: ...


def action[ContextT = object](
    label: TextLike,
    destination: CommandLike[PressEvent[ContextT]] | RouteRef,
    *,
    key: str,
    tone: Tone | Role = Tone.NEUTRAL,
    emphasis: Emphasis = Emphasis.NORMAL,
    available: bool = True,
    allow_grouping: bool | None = None,
    mode: ActionMode | None = None,
    guard: Guard | None = None,
    busy: BusySpec | None = None,
    record: HistoryRecorder | None = None,
    emoji: EmojiLike | None = None,
) -> Action[ContextT]:
    """Show a command such as Save that runs a callback or goes to an endpoint.

    Pass a callback to change the screen the button is on. Pass ``endpoint.to(...)`` to go
    somewhere else or to keep working after this screen closes. An endpoint sees none of the
    screen's state, checks permission itself, and takes none of the callback options below.

    ``available`` controls the rendered enabled state; ``guard`` checks admission when
    a press arrives. A disabled appearance does not replace an authorization check.

    ``emoji`` is decoration beside the label where the target supports it, as on Discord.
    Other targets show the label alone.

    ``record`` reserves the edit before the handler runs. A history uses the action
    label, while a ``Recording`` supplies a separate edit label.
    For an edit with its own inverse, use History.record_operation in the handler.
    Only one entry can be reserved on each history per action.
    """
    label = Text(label)
    has_policy = mode is not None or guard is not None or busy is not None or record is not None
    if isinstance(destination, RouteRef):
        if has_policy or allow_grouping is not None:
            msg = "callback options do not apply to a route; set them where the route is handled"
            raise ValueError(msg)
        target = destination
    elif isinstance(destination, Command):
        if has_policy:
            msg = "set dispatch policy on the command or the action, not both"
            raise ValueError(msg)
        target = Press(destination.handler, destination.policy)
    else:
        if record is not None and mode is ActionMode.PARALLEL_READ:
            message = "a parallel-read action changes nothing, so it has nothing to record"
            raise ValueError(message)
        target = Press(destination, CommandPolicy(mode or ActionMode.EXCLUSIVE, guard, busy), record)
    return Action(
        key,
        label,
        target,
        tone,
        emphasis,
        available,
        allow_grouping,
        emoji=normalize_emoji(emoji),
    )


def history_actions[ContextT = object](
    stack: History | HistoryControls[ContextT],
    *,
    chrome: Chrome = default_chrome,
    undo_key: str = "history.undo",
    redo_key: str = "history.redo",
    hide_unavailable: bool = False,
    describe: Callable[[TextLike, TextLike], TextLike] | None = None,
) -> tuple[Action[ContextT], ...]:
    """Build Undo and Redo from a stack or an owner's bound controls."""
    controls = stack if isinstance(stack, HistoryControls) else HistoryControls[ContextT](stack)
    buttons: list[Action[ContextT]] = []
    for key, verb, handler in (
        (undo_key, chrome.undo, controls.undo),
        (redo_key, chrome.redo, controls.redo),
    ):
        if not handler.available and hide_unavailable:
            continue
        label = handler.label
        text = describe(verb, label) if describe is not None and label is not None else verb
        buttons.append(action(text, handler, key=key, available=handler.available))
    return tuple(buttons)


def toggle[ContextT = object](
    label: TextLike,
    *,
    key: str,
    on: bool = False,
    on_change: CommandLike[ToggleEvent[ContextT]],
    on_label: TextLike | None = None,
    off_label: TextLike | None = None,
    tone: Tone | Role = Tone.NEUTRAL,
    available: bool = True,
    emoji: EmojiLike | None = None,
) -> Toggle[ContextT]:
    """Show an on/off control such as Alerts. Render the current value in ``on``."""
    label = Text(label)
    on_label = None if on_label is None else Text(on_label)
    off_label = None if off_label is None else Text(off_label)
    return Toggle(
        key, label, Controlled.bind(on, on_change), on_label, off_label, tone, available, emoji=normalize_emoji(emoji)
    )


def download(
    source: FileInput,
    *,
    key: str,
    label: TextLike | None = None,
    filename: str | None = None,
    media_type: str | None = None,
    description: TextLike | None = None,
    emphasis: Emphasis = Emphasis.NORMAL,
    spoiler: bool = False,
) -> Download:
    """Offer a path, bytes, binary stream, or URL as a downloadable file.

    Bytes and unnamed streams need filename=. The default label is localized.
    Input ownership and snapshot behavior are the same as file().
    """
    label = None if label is None else Text(label)
    description = None if description is None else Text(description)
    return Download(
        key,
        label,
        file(source, filename=filename, media_type=media_type),
        description,
        emphasis,
        spoiler,
    )


def link(
    label: TextLike,
    url: str,
    *,
    key: str,
    emphasis: Emphasis = Emphasis.NORMAL,
    emoji: EmojiLike | None = None,
) -> Link:
    """Show a link control such as “View documentation” that opens an absolute HTTP(S) URL."""
    label = Text(label)
    return Link(key, label, url, emphasis, emoji=normalize_emoji(emoji))


def routed_action(
    label: TextLike,
    route_id: str,
    *,
    key: str,
    tone: Tone | Role = Tone.NEUTRAL,
    emphasis: Emphasis = Emphasis.NORMAL,
    available: bool = True,
    emoji: EmojiLike | None = None,
) -> RoutedAction:
    """A control the router dispatches, surviving the process that drew it.

    Build ``route_id`` with a `squid_ui.routing.Route` rather than by hand, so an id
    over Discord's budget fails here and not at send time.
    """
    label = Text(label)
    return RoutedAction(key, label, route_id, tone, emphasis, available, emoji=normalize_emoji(emoji))


def action_row[ContextT = object](
    *entries: Conditional[Action[ContextT] | Link | RoutedAction | Toggle[ContextT] | FormTrigger[ContextT]],
    key: str | None = None,
) -> ActionRow[ContextT]:
    """Show controls side by side, such as Save and Cancel.

    Each control stays visible. On Discord, a row can hold up to five buttons.
    Use separate rows for separate steps. An empty row uses no space.
    """
    return ActionRow(key, _collect(entries, (Action, Link, RoutedAction, Toggle, FormTrigger)))


def action_group[ContextT](
    *entries: Conditional[Action[ContextT] | Link | RoutedAction | Toggle[ContextT] | FormTrigger[ContextT]],
    label: TextLike | None = None,
) -> ActionGroup[ContextT]:
    """Set some secondary commands of `actions` apart. The label only shows inside an overflow menu."""
    return ActionGroup(_collect(entries, (Action, Link, RoutedAction, Toggle, FormTrigger)), label)


def actions[ContextT](
    *entries: Conditional[Action[ContextT] | Link | RoutedAction | Toggle[ContextT] | FormTrigger[ContextT]],
    key: str,
    overflow: Literal["wrap", "menu", "menu_first"] | ControlOverflow,
    flexibility: Flexibility = Flexibility.NORMAL,
    more: Iterable[
        Conditional[
            Action[ContextT] | Link | RoutedAction | Toggle[ContextT] | FormTrigger[ContextT] | ActionGroup[ContextT]
        ]
    ] = (),
) -> Actions[ContextT]:
    """Lay out a set of commands that can use more than one row.

    Use "wrap" to keep each command visible, or "menu" to let eligible actions
    move into a menu when space is tight. "menu_first" prefers a menu when one
    is available. Forms, toggles, and links keep their own controls.

    Put less common commands of any kind in ``more``. Discord Components V2 shows two to
    eight of them behind a "\N{HORIZONTAL ELLIPSIS}" button; elsewhere they follow the others as buttons.
    Use `action_group` to set some of them apart in the menu.
    """
    kinds = (Action, Link, RoutedAction, Toggle, FormTrigger)
    groups: list[ActionGroup[ContextT]] = []
    joins_previous = False
    for entry in _collect(tuple(more), (*kinds, ActionGroup)):
        if isinstance(entry, ActionGroup):
            groups.append(entry)
            joins_previous = False
        elif joins_previous:
            groups[-1] = ActionGroup((*groups[-1].controls, entry))
        else:
            groups.append(ActionGroup((entry,)))
            joins_previous = True
    return Actions(
        (*_collect(entries, kinds), *(control for group in groups for control in group.controls)),
        key,
        ControlOverflow(overflow),
        flexibility,
        tuple(MoreGroup(len(group.controls), group.label) for group in groups),
    )


def choice(
    label: TextLike,
    *,
    key: str,
    description: TextLike | None = None,
    available: bool = True,
    tone: Tone | Role = Tone.NEUTRAL,
    emoji: EmojiLike | None = None,
) -> Choice:
    """One option of a `choices` control; ``key`` is the value it submits."""
    label = Text(label)
    description = None if description is None else Text(description)
    return Choice(key, label, description, available, tone, emoji=normalize_emoji(emoji))


def choice_row(*entries: Conditional[Choice], label: TextLike | None = None) -> ChoiceRow:
    """Choices that sit side by side in `choices`, like one row of seats named ``label``."""
    return ChoiceRow(_collect(entries, (Choice,)), None if label is None else Text(label))


def choices[ContextT = object](
    *entries: Conditional[Choice] | Conditional[ChoiceRow],
    key: str,
    selection: tuple[str, ...] | None = None,
    on_change: CommandLike[ChoiceEvent[ContextT]],
    minimum: int = 1,
    maximum: int = 1,
    flexibility: Flexibility = Flexibility.NORMAL,
    placeholder: TextLike | None = None,
    available: bool = True,
) -> Choices[ContextT]:
    """Offer named options, such as sort order. Targets usually show a select menu.

    Pass `choice_row` entries instead when position matters, such as a seat map: targets
    then prefer buttons laid out in those rows. With ``on_change`` alone the selection
    stays empty, so each pick acts as a command.
    """
    collected = _collect(entries, (Choice, ChoiceRow))
    rows = tuple(entry for entry in collected if isinstance(entry, ChoiceRow))
    if rows and len(rows) != len(collected):
        message = "Cannot mix Choice and ChoiceRow entries"
        raise TypeError(message)
    flat = tuple(choice for row in rows for choice in row.choices) if rows else cast(tuple[Choice, ...], collected)
    return Choices(
        key,
        flat,
        Controlled.bind(selection or (), on_change),
        minimum,
        maximum,
        flexibility,
        available=available,
        retained=selection is not None,
        rows=rows,
        placeholder=Text(placeholder) if placeholder is not None else None,
    )


def entity_choice(
    ref: EntityRef,
    label: TextLike,
    *,
    description: TextLike | None = None,
    available: bool = True,
) -> EntityChoice:
    """One enumerated fallback for an entity picker."""
    label = Text(label)
    description = None if description is None else Text(description)
    return EntityChoice(ref, label, description, available)


def entity_picker[ContextT = object](
    *entries: Conditional[EntityChoice],
    key: str,
    entity_type: EntityType,
    selection: tuple[EntityRef, ...] = (),
    on_change: CommandLike[EntityEvent[ContextT]],
    minimum: int = 1,
    maximum: int = 1,
    conversation_types: tuple[ConversationType, ...] = (),
    placeholder: TextLike | None = None,
    flexibility: Flexibility = Flexibility.NORMAL,
) -> EntityPicker[ContextT]:
    """Let readers choose an entity, such as a Discord channel, using the target's picker."""
    placeholder = None if placeholder is None else Text(placeholder)
    return EntityPicker(
        key,
        entity_type,
        _collect(entries, (EntityChoice,)),
        Controlled.bind(selection, on_change),
        minimum,
        maximum,
        conversation_types,
        placeholder,
        flexibility,
    )


def rating[ContextT = object](
    *,
    key: str,
    maximum: int = 5,
    value: int | None = None,
    on_change: CommandLike[ScaleEvent[ContextT]],
    labels: Mapping[int, TextLike] | None = None,
) -> Choices[ContextT]:
    """Build a single-select ordinal scale from 1 through maximum.

    Default labels use cumulative stars through five points and numbers above five.
    Changes arrive as integer ScaleEvent values; the target planner chooses the actual
    control representation.
    """
    if maximum < 2:
        message = "maximum must be at least 2"
        raise ValueError(message)
    points = range(1, maximum + 1)
    named = {} if labels is None else labels
    entries = tuple(
        choice(named[point] if point in named else _stars(point, maximum), key=str(point)) for point in points
    )
    selected = () if value is None else (str(value),)
    if isinstance(on_change, Command):
        selection = Controlled(selected, PickScalePoint(on_change.handler), on_change.policy)
    else:
        selection = Controlled(selected, PickScalePoint(on_change))
    return Choices(key, entries, selection, minimum=1, maximum=1)


def _stars(point: int, maximum: int) -> str:
    """The default label for one scale point.

    Cumulative stars while the control is still a button row; above that a select of ten
    star strings is unreadable, so the number speaks for itself.
    """
    return "\N{BLACK STAR}" * point if maximum <= 5 else str(point)


def routed_choices(
    *entries: Conditional[Choice],
    route_id: str,
    key: str,
    placeholder: TextLike | None = None,
    minimum: int = 1,
    maximum: int = 1,
    available: bool = True,
    selected: tuple[str, ...] = (),
) -> RoutedChoices:
    """A stateless string picker dispatched by ``route_id`` with selected choice keys."""
    placeholder = None if placeholder is None else Text(placeholder)
    return RoutedChoices(
        key,
        _collect(entries, (Choice,)),
        route_id,
        placeholder,
        minimum,
        maximum,
        available,
        selected,
    )


def nav_option(label: TextLike, *, key: str, available: bool = True) -> NavOption:
    """One place `navigation` can go."""
    label = Text(label)
    return NavOption(key, label, available)


def navigation[ContextT = object](
    *entries: Conditional[NavOption],
    key: str,
    current: str | None = None,
    on_change: CommandLike[NavigateEvent[ContextT]] | None = None,
    display: NavigationDisplay = NavigationDisplay.AUTO,
    flexibility: Flexibility = Flexibility.STABLE,
) -> Navigation[ContextT]:
    """Offer named views, such as Server and Voting. Open on ``current`` or the first view.

    Without ``on_change``, the runtime remembers where the reader went.
    """
    return Navigation(
        key,
        _collect(entries, (NavOption,)),
        layout_owner(current, on_change),
        display,
        flexibility,
    )
