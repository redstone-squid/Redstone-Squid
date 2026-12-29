"""Remember how an interface is being viewed between renders.

PresentationState holds selected pages, open details, and other control values
managed by the UI runtime. These values affect how application data is displayed
without changing that data. Planners read them and return SessionUpdate values;
frontends apply those updates after successful delivery.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from squid_ui._placements import PlacementScope, PlacementScopes
from squid_ui.layout import ElementRef, RegionRef, navigation_sequence
from squid_ui.refs import Pointer

if TYPE_CHECKING:
    from squid_ui.planning.composition import OccurrenceId
    from squid_ui.planning.composition_state import RetainedComposition

from squid_ui.pages import FIRST_POSITION, PagePosition, ReadingPosition, resolve_page_position


@dataclass(frozen=True, slots=True)
class CursorState:
    """A position in keyed presentation content."""

    position: PagePosition = FIRST_POSITION
    extent: int = 1
    fingerprint: str = ""
    source_order: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class RevealRequest:
    scope: PlacementScope | RegionRef
    reference: Pointer | ElementRef[Any]
    sequence: int


type NodeValue = bool | str | None
"""A reader's change to a runtime-owned layout node: open, or the chosen key."""


@dataclass(frozen=True, slots=True)
class RegionAllocation:
    key: str
    costs: tuple[tuple[str, int], ...]
    page_sizes: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class RegionLayoutState:
    """The delivered regions, and the fingerprint of the document each message showed.

    A regionless message has an empty fingerprint.
    """

    fingerprints: tuple[str, ...]
    allocations: tuple[RegionAllocation, ...]


@dataclass(slots=True)
class PresentationState:
    """Navigation and control values for one mounted interface, indexed by node key.

    For example, two pagers with different keys retain independent positions across
    renders. A control owned by the application takes its value from application
    state on every render.

    Use the mutators or apply_updates so a change also advances revision. Planner
    caches use that revision to notice changes; directly editing the dictionaries
    bypasses the check and can leave a previous plan reusable.
    """

    placements: PlacementScopes = field(
        default_factory=PlacementScopes, kw_only=True, repr=False, compare=False, metadata={"stable_identity": False}
    )
    retained_composition: RetainedComposition | None = field(
        default=None, kw_only=True, repr=False, compare=False, metadata={"stable_identity": False}
    )
    forms: Mapping[OccurrenceId, str] = field(
        default_factory=dict, kw_only=True, repr=False, compare=False, metadata={"stable_identity": False}
    )
    """Offer keys on the delivered display. Planning keeps them when another layout is only equally good."""
    pending_reveals: dict[tuple[PlacementScope, Pointer | ElementRef[Any]], RevealRequest] = field(
        default_factory=dict, kw_only=True, repr=False
    )
    delivered_reveals: dict[RegionRef, int] = field(default_factory=dict, init=False, repr=False)
    pending_positions: dict[str, PagePosition] = field(default_factory=dict, kw_only=True)
    pending_position_sequence: dict[str, int] = field(default_factory=dict, kw_only=True, repr=False)
    region_layout: RegionLayoutState | None = field(default=None, kw_only=True)
    cursors: dict[str, CursorState] = field(default_factory=dict)
    node_values: dict[str, NodeValue] = field(default_factory=dict)
    """Values readers gave runtime-owned nodes, by node key. Read them with
    ``.get(key, initial)``: a stored None is an explicit choice, unlike a missing key."""
    _revision: int = field(default=0, init=False, repr=False, compare=False, metadata={"stable_identity": False})

    def __post_init__(self) -> None:
        self.placements.on_reveal = self.request_reveal

    @property
    def revision(self) -> int:
        """Monotonic identity of changes to this live presentation session."""
        return self._revision

    def _touch(self) -> None:
        self._revision += 1

    def cursor(self, key: str) -> CursorState:
        return self.cursors.get(key, CursorState())

    def move_cursor(self, key: str, position: PagePosition) -> None:
        """Store one resolved position within the cursor's known extent."""
        current = self.cursor(key)
        selected = resolve_page_position(override=position, upper_bound=current.extent - 1)
        updated = CursorState(
            PagePosition(selected.anchor, selected.page),
            extent=current.extent,
            fingerprint=current.fingerprint,
            source_order=current.source_order,
        )
        if updated != current:
            self.cursors[key] = updated
            self._touch()

    def request_cursor(self, key: str, position: PagePosition) -> None:
        """Request a page without advancing the position of the committed display."""
        self.pending_positions[key] = position
        self.pending_position_sequence[key] = next(navigation_sequence)
        self._touch()

    def request_reveal(self, scope: PlacementScope, reference: Pointer, sequence: int | None = None) -> None:
        """Queue an accepted action's navigation intent without moving delivered cursors."""
        request = RevealRequest(scope, reference, sequence if sequence is not None else next(navigation_sequence))
        previous = self.pending_reveals.get((scope, reference))
        if previous is not None and previous.sequence > request.sequence:
            return
        self.pending_reveals[scope, reference] = request
        self._touch()

    def reset_cursor(self, key: str | None = None) -> None:
        if key is None:
            if not self.cursors and not self.pending_positions:
                return
            self.pending_positions.clear()
            self.pending_position_sequence.clear()
            self.cursors.clear()
            self._touch()
        else:
            pending = self.pending_positions.pop(key, None)
            self.pending_position_sequence.pop(key, None)
            if self.cursors.pop(key, None) is not None or pending is not None:
                self._touch()

    def set_node_value(self, key: str, value: NodeValue) -> None:
        if key not in self.node_values or self.node_values[key] != value:
            self.node_values[key] = value
            self._touch()

    def apply_updates(self, updates: Sequence[SessionUpdate]) -> None:
        """Apply staged writes in order and increment revision once if any stored value changes."""
        changed = False
        for update in updates:
            match update:
                case RevealsConsumed(requests=requests):
                    for request in requests:
                        if isinstance(request.scope, RegionRef):
                            if self.delivered_reveals.get(request.scope, 0) < request.sequence:
                                self.delivered_reveals[request.scope] = request.sequence
                                changed = True
                            continue
                        key = (request.scope, request.reference)
                        if self.pending_reveals.get(key) is request:
                            del self.pending_reveals[key]
                            changed = True
                case RetainedCompositionUpdate(state=state):
                    if self.retained_composition is not state:
                        self.retained_composition = state
                        changed = True
                case FormsUpdate(forms=forms):
                    if self.forms != forms:
                        self.forms = forms
                        changed = True
                case RegionLayoutUpdate(state=state):
                    if self.region_layout != state:
                        self.region_layout = state
                        changed = True
                case CursorUpdate(key=key, state=cursor, requested=requested):
                    if requested is not None and self.pending_positions.get(key) == requested:
                        del self.pending_positions[key]
                        self.pending_position_sequence.pop(key, None)
                        changed = True
                    if self.cursors.get(key) != cursor:
                        self.cursors[key] = cursor
                        changed = True
                case PartDelivered():
                    update.position.deliver(update.part, update.parts, update.first, update.sequence)
                case ActivePagers(keys=keys):
                    for stale in tuple(self.pending_positions):
                        if stale not in keys:
                            del self.pending_positions[stale]
                            self.pending_position_sequence.pop(stale, None)
                            changed = True
                    for stale in tuple(self.cursors):
                        if stale not in keys:
                            del self.cursors[stale]
                            changed = True
        if changed:
            self._touch()


# --- Planning's writes, staged ------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RevealsConsumed:
    requests: tuple[RevealRequest, ...]


@dataclass(frozen=True, slots=True)
class CursorUpdate:
    key: str
    state: CursorState
    requested: PagePosition | None = None


@dataclass(frozen=True, slots=True)
class ActivePagers:
    """The keys still backed by a pager; every other cursor is forgotten."""

    keys: frozenset[str]


@dataclass(frozen=True, slots=True)
class RegionLayoutUpdate:
    state: RegionLayoutState


@dataclass(frozen=True, slots=True)
class RetainedCompositionUpdate:
    state: RetainedComposition | None


@dataclass(frozen=True, slots=True)
class FormsUpdate:
    forms: Mapping[OccurrenceId, str]


@dataclass(frozen=True, slots=True)
class PartDelivered:
    position: ReadingPosition
    part: int
    parts: int
    first: int
    sequence: int


type SessionUpdate = (
    PartDelivered
    | RevealsConsumed
    | RetainedCompositionUpdate
    | FormsUpdate
    | CursorUpdate
    | ActivePagers
    | RegionLayoutUpdate
)
"""One presentation write that planning decided on but did not perform.

Planning only reads the session, and returns what it would have written. A frontend
applies these once its render has actually reached the user, so a failed delivery leaves
the reader exactly where the message still shows them.
"""


@runtime_checkable
class Focusable[Target](Protocol):
    """Reveal named content, independently of keyboard focus or delivery target.

    Each call changes the current location once; rendering must not reapply it.
    Implementations may defer a request until loading completes. Calling focus
    again replaces that request or changes the location of an already loaded item.
    Targets describe public locations, not paths through the rendered tree.
    """

    def focus_targets(self) -> frozenset[Target]:
        """Return the locations currently available to this instance."""
        ...

    def focus(self, target: Target) -> None:
        """Reveal a location, raising ValueError if it is unavailable.

        This changes presentation state without firing user-action callbacks.
        The host remains responsible for delivering the resulting render.
        """
        ...
