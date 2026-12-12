"""Resolve accepted reveal commands against materialized candidate content."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from squid_ui.authoring.presentations import SemanticRef
from squid_ui.errors import LayoutError
from squid_ui.interactions.ownership import Controlled
from squid_ui.layout import ElementRef, RegionRef
from squid_ui.pages import Continuation, PageOwnership, RoutedPage, resolve_page
from squid_ui.planning.composition import OccurrenceId
from squid_ui.planning.semantic_capture import SemanticCapture
from squid_ui.planning.semantic_index import SemanticGraph
from squid_ui.presentation_state import PresentationState, RevealRequest, RevealsConsumed


class _Region(Protocol):
    @property
    def anchors(self) -> tuple[frozenset[SemanticRef], ...]: ...

    @property
    def source_prefix(self) -> tuple[str, ...]: ...

    @property
    def cursor_key(self) -> str: ...

    @property
    def owner(self) -> PageOwnership: ...


@dataclass(frozen=True, slots=True)
class RevealResolution:
    request: RevealRequest
    coordinates: Mapping[OccurrenceId, int]

    def settled(self, desired: Mapping[OccurrenceId, int], visible: Mapping[OccurrenceId, int]) -> bool:
        superseded = any(desired.get(region) != page for region, page in self.coordinates.items())
        return superseded or all(visible.get(region) == page for region, page in self.coordinates.items())


@dataclass(frozen=True, slots=True)
class PendingReveals:
    """The session's accepted reveal commands, resolved to the pages they demand."""

    resolutions: tuple[RevealResolution, ...] = ()
    destinations: Mapping[OccurrenceId, int] = field(default_factory=dict)

    @classmethod
    def resolve(
        cls,
        graph: SemanticGraph[Any, Any],
        presentation: PresentationState,
        regions: Mapping[OccurrenceId, _Region],
        consume: Callable[[int], None] = lambda _amount: None,
    ) -> PendingReveals:
        # A navigator retains the requested identity through the fetch. Only the
        # first delivered layout for this revision should follow that identity.
        targets = [
            (region, owner.anchor)
            for region in regions.values()
            if isinstance(owner := region.owner, Continuation)
            and isinstance(owner.anchor, ElementRef)
            and region.cursor_key not in presentation.cursors
        ]
        if not presentation.pending_reveals and not targets:
            return cls()
        resolver = RevealResolver(graph, consume)
        destinations: dict[OccurrenceId, int] = {}
        for region, reference in targets:
            matches = resolver.capture.elements(reference, within=RegionRef(region.source_prefix))
            destinations.update(resolver.coordinates(reference, matches, regions))
        return cls(
            resolver.resolve(
                tuple(presentation.pending_reveals.values()), regions, presentation.pending_position_sequence
            ),
            destinations,
        )

    @property
    def pages(self) -> Mapping[OccurrenceId, int]:
        return {
            **self.destinations,
            **{region: page for resolution in self.resolutions for region, page in resolution.coordinates.items()},
        }

    def consumed(self, visible: Mapping[OccurrenceId, int]) -> RevealsConsumed:
        """Retire the reveals that the displayed view settled."""
        pages = self.pages
        return RevealsConsumed(
            tuple(resolution.request for resolution in self.resolutions if resolution.settled(pages, visible))
        )


class RevealResolver:
    def __init__(self, graph: SemanticGraph[Any, Any], consume: Callable[[int], None] = lambda _amount: None) -> None:
        self.capture = SemanticCapture(graph, consume)
        self.consume = consume

    def resolve(
        self,
        requests: Sequence[RevealRequest],
        regions: Mapping[OccurrenceId, _Region],
        position_sequence: Mapping[str, int],
    ) -> tuple[RevealResolution, ...]:
        resolutions: list[RevealResolution] = []
        for request in sorted(requests, key=lambda item: item.sequence):
            scope = request.scope
            coordinates: dict[OccurrenceId, int] = {}
            if scope.active and scope.placements.for_key(scope.path + ".") is scope:
                lineage = sorted(
                    {
                        candidate.path
                        for candidate in scope.placements.scopes.values()
                        if candidate.active
                        and (
                            candidate.path == scope.path
                            or candidate.path == "$"
                            or scope.path.startswith(candidate.path + ".")
                        )
                    },
                    key=lambda path: (path.count("."), len(path)),
                    reverse=True,
                )
                reference = request.reference
                matches = ()
                for path in lineage:
                    self.consume(1 + len(self.capture.references))
                    matches = self.capture.elements(reference, owner=path)
                    if matches:
                        break
                coordinates = self.coordinates(reference, matches, regions)
            if any(position_sequence.get(regions[region].cursor_key, 0) > request.sequence for region in coordinates):
                coordinates.clear()
            resolutions.append(RevealResolution(request, coordinates))
        return tuple(resolutions)

    def coordinates(
        self, reference: ElementRef[object], matches: tuple[SemanticRef, ...], regions: Mapping[OccurrenceId, _Region]
    ) -> dict[OccurrenceId, int]:
        """Resolve both collection and event destinations through every enclosing region."""
        coordinates: dict[OccurrenceId, int] = {}
        if len(matches) > 1:
            message = f"ambiguous reveal reference: {reference.keys!r}"
            raise LayoutError(message)
        if matches:
            target = matches[0].keys
            for identity, region in regions.items():
                self.consume(1)
                if target[: len(region.source_prefix)] != region.source_prefix:
                    continue
                for page, sources in enumerate(region.anchors):
                    self.consume(1 + len(sources))
                    if any(
                        source.keys[: len(target)] == target or target[: len(source.keys)] == source.keys
                        for source in sources
                    ):
                        if (
                            isinstance(region.owner, Controlled | RoutedPage)
                            and resolve_page(region.owner.value, len(region.anchors)) != page
                        ):
                            message = "event.reveal() cannot move application-owned pagination"
                            raise LayoutError(message)
                        coordinates[identity] = page
                        break
        return coordinates
