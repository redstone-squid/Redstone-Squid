"""Choose visible pages and stage their presentation state during planning.

A materialized pager already has all its content, so its cursor offset is a page
index. Each pager asks the coordinator which page it shows, then records the page
it actually displays. The resulting updates accompany the scene; the frontend
applies them after delivery succeeds. A controlled pager takes its page from the
application instead, so the coordinator neither reads nor stores a cursor for it.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from hashlib import blake2s

from squid_ui import scene
from squid_ui.errors import LayoutInvariantError
from squid_ui.interactions.ownership import Controlled
from squid_ui.layout import Fact, Known
from squid_ui.pages import (
    FIRST_PAGE,
    InitialPage,
    PageOwnership,
    PagePosition,
    PagePositionPolicy,
    RoutedPage,
    resolve_page,
    resolve_page_position,
)
from squid_ui.presentation_state import (
    ActivePagers,
    CursorState,
    CursorUpdate,
    PresentationState,
    SessionUpdate,
)


@dataclass(frozen=True, slots=True)
class MaterializedCursorRequest:
    """What a materialized slicer knows before choosing its visible segment.

    An empty fingerprint means the content identity is not known yet, as when only
    one view is certified, so a remembered position is trusted rather than stale.
    """

    key: str
    extent: int
    fingerprint: str = ""
    anchors: Mapping[str, int] | None = None
    owner: PageOwnership = FIRST_PAGE
    source_order: tuple[str, ...] = ()

    def anchor_on(self, position: PagePosition) -> str | None:
        """The anchor to remember for a displayed page: the position's own, else the page's first source."""
        anchors = self.anchors or {}
        if position.anchor is not None and anchors.get(position.anchor) == position.page:
            return position.anchor
        return next((key for key in self.source_order if anchors.get(key) == position.page), None)


def recover_anchor(anchor: str | None, previous: tuple[str, ...], available: Mapping[str, int]) -> str | None:
    """Follow an anchor or its nearest old neighbor, preferring the successor on ties."""
    if anchor in available:
        return anchor
    if anchor is None or anchor not in previous:
        return None
    center = previous.index(anchor)
    for distance in range(1, max(center + 1, len(previous) - center)):
        for index in (center + distance, center - distance):
            if 0 <= index < len(previous) and previous[index] in available:
                return previous[index]
    return None


def content_fingerprint(parts: Sequence[str]) -> str:
    """Hash the identity of all content owned by a materialized slicer."""
    digest = blake2s(digest_size=16)
    for part in parts:
        encoded = part.encode()
        digest.update(len(encoded).to_bytes(8, "big"))
        digest.update(encoded)
    return digest.hexdigest()


@dataclass(slots=True)
class CursorCoordinator:
    """Decide which page each pager of one candidate shows, and stage the updates.

    Give each candidate its own coordinator so a rejected layout cannot change
    remembered positions or contribute pagers to the selected scene. `positions`
    are the caller's explicit positions by cursor key.
    """

    session: PresentationState
    positions: Mapping[str, PagePosition] = field(default_factory=dict)
    policy: PagePositionPolicy = resolve_page_position
    _pagers: list[scene.Pager] = field(default_factory=list, init=False)
    _granted: set[str] = field(default_factory=set, init=False)
    _updates: list[SessionUpdate] = field(default_factory=list, init=False)

    def grant(
        self, request: MaterializedCursorRequest, *, page: int | None = None, reveal: int | None = None
    ) -> PagePosition:
        """Resolve the page one pager shows, clamped to its extent.

        Precedence, highest first: an explicit page coordinate (`page`), an
        application-owned page, an explicit position, an accepted reveal, a pending
        page turn, then the remembered position, followed by its anchor and dropped
        when the content changed, or else the initial page.
        """
        extent = max(1, request.extent)
        owner = request.owner
        if page is not None:
            return PagePosition(page=max(0, min(page, extent - 1)))
        if isinstance(owner, Controlled | RoutedPage):
            return PagePosition(page=resolve_page(owner.value, extent))
        explicit = self.positions.get(request.key)
        if explicit is None and reveal is not None:
            return PagePosition(page=max(0, min(reveal, extent - 1)))
        cursor = self.session.cursor(request.key)
        anchor = recover_anchor(cursor.position.anchor, cursor.source_order, request.anchors or {})
        anchored_page = None if request.anchors is None or anchor is None else request.anchors.get(anchor)
        override = explicit or self.session.pending_positions.get(request.key)
        if isinstance(owner, InitialPage) and request.key not in self.session.cursors and request.anchors is not None:
            assert isinstance(owner.anchor, str)
            revealed = request.anchors.get(owner.anchor)
            if revealed is not None and override is None:
                override = PagePosition(owner.anchor, revealed)
        return self.policy(
            override=override,
            anchored=PagePosition(anchor, anchored_page) if anchored_page is not None else None,
            stale=bool(cursor.fingerprint and request.fingerprint and cursor.fingerprint != request.fingerprint),
            stored=cursor.position if request.key in self.session.cursors else None,
            initial=PagePosition(page=resolve_page(owner.initial, extent)),
            upper_bound=extent - 1,
        )

    def record(
        self,
        request: MaterializedCursorRequest,
        position: PagePosition,
        *,
        anchor: str | None = None,
        count: Fact[int],
    ) -> None:
        """Stage the cursor and scene pager produced by a materialized slice."""
        if request.key in self._granted:
            message = f"duplicate cursor key {request.key!r}"
            raise LayoutInvariantError(message)
        self._granted.add(request.key)
        extent = max(1, request.extent)
        if extent <= 1 and not isinstance(request.owner, InitialPage) and not request.source_order:
            return
        resolved = PagePosition(anchor, position.page)
        if extent > 1:
            self._pagers.append(
                scene.Pager(
                    key=request.key,
                    page=resolved.page,
                    pages=count.value if isinstance(count, Known) else None,
                    content_fingerprint=request.fingerprint,
                )
            )
        if not isinstance(request.owner, Controlled | RoutedPage):
            self._updates.append(
                CursorUpdate(
                    request.key,
                    CursorState(
                        resolved,
                        extent,
                        request.fingerprint,
                        request.source_order,
                    ),
                    requested=self.session.pending_positions.get(request.key),
                )
            )

    @property
    def pagers(self) -> tuple[scene.Pager, ...]:
        return tuple(self._pagers)

    @property
    def updates(self) -> tuple[SessionUpdate, ...]:
        """Return staged writes followed by garbage collection of absent cursors.

        Controlled pagers have no stored cursor, so a cursor left from when one was
        uncontrolled is collected too.
        """
        kept = frozenset(update.key for update in self._updates if isinstance(update, CursorUpdate))
        return (*self._updates, ActivePagers(kept))
