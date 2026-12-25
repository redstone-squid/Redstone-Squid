"""Allocate signup entries to named slots and show who holds each one.

Each RosterEntry requests one RosterSlot. place_roster fills slots in signup order,
then waitlists or rejects entries whose requested slot is full. Roster lays the
resulting RosterPlacement out as one section per slot; the application still owns
storing and changing signups.
"""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from functools import partial

import squid_ui as ui
from squid_ui.chrome import Chrome
from squid_ui.chrome import default as default_chrome
from squid_ui.content.text import TextLike
from squid_ui.palette import Role, Tone
from squid_ui.routing import RouteRef
from squid_ui.target_types import RenderTarget


@dataclass(frozen=True, slots=True)
class RosterSlot:
    """A named roster destination; capacity None is unlimited and zero admits nobody."""

    key: str
    label: TextLike
    capacity: int | None = None
    tone: Tone | Role = Tone.NEUTRAL

    def __post_init__(self) -> None:
        if not self.key:
            message = "roster slot key must not be empty"
            raise ValueError(message)
        if self.capacity is not None and self.capacity < 0:
            message = "roster slot capacity must not be negative"
            raise ValueError(message)


class RosterOverflow(StrEnum):
    """What allocation does with an entry after its requested slot fills."""

    REJECT = "reject"
    WAITLIST = "waitlist"


@dataclass(frozen=True, slots=True)
class RosterEntry:
    """One actor's requested roster slot."""

    actor_id: str
    display: TextLike
    slot: str
    joined_at: datetime | None = None

    def __post_init__(self) -> None:
        if not self.actor_id:
            message = "roster actor id must not be empty"
            raise ValueError(message)
        if not self.slot:
            message = "roster entry slot must not be empty"
            raise ValueError(message)


class RosterStatus(StrEnum):
    """The allocation outcome for one actor."""

    SEATED = "seated"
    WAITLISTED = "waitlisted"
    REJECTED = "rejected"


@dataclass(frozen=True, slots=True)
class RosterGroup:
    """One slot paired with the entries allocated to it."""

    slot: RosterSlot
    members: tuple[RosterEntry, ...]


@dataclass(frozen=True, slots=True)
class RosterPlacement:
    """A complete immutable allocation of one roster ledger."""

    groups: tuple[RosterGroup, ...]
    waitlist: tuple[RosterEntry, ...]
    rejected: tuple[RosterEntry, ...]
    overflow: RosterOverflow

    @property
    def rejects_overflow(self) -> bool:
        """Whether full-slot entries were rejected rather than waitlisted."""
        return self.overflow is RosterOverflow.REJECT

    def group(self, slot: str) -> RosterGroup:
        """Return the allocation group named by ``slot``."""
        if group := next((group for group in self.groups if group.slot.key == slot), None):
            return group
        message = f"unknown roster slot {slot!r}"
        raise KeyError(message)

    def status(self, actor_id: str) -> RosterStatus | None:
        """Return the actual allocation outcome for ``actor_id``, if present."""
        if any(entry.actor_id == actor_id for group in self.groups for entry in group.members):
            return RosterStatus.SEATED
        if any(entry.actor_id == actor_id for entry in self.waitlist):
            return RosterStatus.WAITLISTED
        if any(entry.actor_id == actor_id for entry in self.rejected):
            return RosterStatus.REJECTED
        return None


def place_roster(
    entries: Sequence[RosterEntry],
    slots: Sequence[RosterSlot],
    *,
    overflow: RosterOverflow = RosterOverflow.WAITLIST,
) -> RosterPlacement:
    """Allocate each entry to its requested slot, respecting capacity and overflow policy.

    Dated entries come first in timestamp order, with input order breaking ties. Undated
    entries follow in input order. Groups retain slot declaration order. Actor IDs and
    slot keys must be unique, every requested slot must exist, and timestamps must have
    compatible timezone awareness.
    """
    slot_by_key = {slot.key: slot for slot in slots}
    if len(slot_by_key) != len(slots):
        message = "roster slot keys must be unique"
        raise ValueError(message)
    actor_ids = {entry.actor_id for entry in entries}
    if len(actor_ids) != len(entries):
        message = "a roster ledger may contain each actor only once"
        raise ValueError(message)
    if unknown := next((entry.slot for entry in entries if entry.slot not in slot_by_key), None):
        message = f"roster entry refers to unknown slot {unknown!r}"
        raise ValueError(message)

    dated = [(index, entry) for index, entry in enumerate(entries) if entry.joined_at is not None]
    undated = [(index, entry) for index, entry in enumerate(entries) if entry.joined_at is None]
    try:
        dated.sort(key=lambda item: (item[1].joined_at, item[0]))
    except TypeError as error:
        message = "roster joined_at values must use compatible timezone awareness"
        raise ValueError(message) from error

    members: dict[str, list[RosterEntry]] = {slot.key: [] for slot in slots}
    waitlist: list[RosterEntry] = []
    rejected: list[RosterEntry] = []
    for _index, entry in (*dated, *undated):
        slot = slot_by_key[entry.slot]
        if slot.capacity is None or len(members[slot.key]) < slot.capacity:
            members[slot.key].append(entry)
        elif overflow is RosterOverflow.WAITLIST:
            waitlist.append(entry)
        else:
            rejected.append(entry)

    return RosterPlacement(
        groups=tuple(RosterGroup(slot, tuple(members[slot.key])) for slot in slots),
        waitlist=tuple(waitlist),
        rejected=tuple(rejected),
        overflow=overflow,
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class Roster[ContextT = object]:
    """Lay out a placement: one section per slot with its members and join control, then the waitlist.

    ``on_join`` receives the slot key. For a card that must keep working after a restart,
    pass ``routes`` instead: one ``endpoint.bind(...)`` per slot key. With neither, slots have no join
    control. Members of a long slot continue onto later pages under the repeated slot
    heading, with the join control repeated too. Pass the active chrome,
    ``ui.use(ui.chrome.current, default=ui.chrome.default)`` in a component, to localize
    the counts and labels. Use the builders to arrange the slots yourself.
    """

    placement: RosterPlacement
    key: str
    on_join: Callable[[str, ui.PressEvent[ContextT]], Awaitable[None]] | None = None
    routes: Mapping[str, RouteRef] | None = None
    locked: bool = False
    chrome: Chrome = default_chrome

    def __post_init__(self) -> None:
        if self.on_join is not None and self.routes is not None:
            message = "Specify at most one of on_join or routes"
            raise ValueError(message)
        if self.routes is not None and set(self.routes) != {group.slot.key for group in self.placement.groups}:
            message = "routes must contain exactly one route for every slot"
            raise ValueError(message)

    def full(self, slot: str) -> bool:
        """Whether the slot is at capacity and turns away new entries."""
        group = self.placement.group(slot)
        capacity = group.slot.capacity
        return self.placement.rejects_overflow and capacity is not None and len(group.members) >= capacity

    def join(self, slot: str) -> ui.semantic.Action[ContextT] | None:
        """Build the slot's join button, disabled while locked or full."""
        target = self.placement.group(slot).slot
        available = not self.locked and not self.full(slot)
        key = f"{self.key}.{slot}"
        if self.on_join is not None:
            return ui.action(target.label, partial(self.on_join, slot), key=key, available=available, tone=target.tone)
        if self.routes is not None:
            return ui.action(target.label, self.routes[slot], key=key, available=available, tone=target.tone)
        return None

    def section(self, slot: str) -> ui.LayoutNode[RenderTarget, ContextT]:
        """Show the slot's count and members, with a full notice and its join control beneath."""
        group = self.placement.group(slot)
        join = self.join(slot)
        footer = (
            self.full(slot) and ui.paragraph(self.chrome.full),
            join is not None and ui.action_row(join),
        )
        return self._section(
            t"{group.slot.label} — {self.chrome.slot_count(len(group.members), group.slot.capacity)}",
            group.members,
            tuple(node for node in footer if node),
            f"{self.key}.{slot}.members",
        )

    def waitlist(self) -> ui.LayoutNode[RenderTarget, ContextT] | None:
        """Show the waitlist, or None when it is empty."""
        if not self.placement.waitlist:
            return None
        return self._section(self.chrome.waitlist, self.placement.waitlist, (), f"{self.key}.waitlist")

    def render(self) -> ui.LayoutNode[RenderTarget, ContextT]:
        """Stack every slot's section, then the waitlist."""
        return ui.stack(
            *(self.section(group.slot.key) for group in self.placement.groups), self.waitlist(), key=self.key
        )

    @staticmethod
    def _section(
        heading: TextLike,
        members: tuple[RosterEntry, ...],
        footer: tuple[ui.LayoutNode[RenderTarget, ContextT], ...],
        members_key: str,
    ) -> ui.LayoutNode[RenderTarget, ContextT]:
        lines = (
            ui.bullets(
                *(ui.bullet(member.display, key=member.actor_id) for member in members), key=members_key, flows=True
            ).spill()
            if members
            else None
        )
        node = ui.section(lines, title=heading, footer=footer)
        return node if members else node.unbreakable()


__all__ = [
    "Roster",
    "RosterEntry",
    "RosterGroup",
    "RosterOverflow",
    "RosterPlacement",
    "RosterSlot",
    "RosterStatus",
    "place_roster",
]
