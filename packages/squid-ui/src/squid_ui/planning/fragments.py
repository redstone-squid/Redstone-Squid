"""Legal contiguous fragments of a selected composition.

Targets expose leaf units and continuation payloads. Flow offers expose child
boundaries. Nested regions remain one unit in their parent, while unbreakable
offers suppress all internal breaks. The selected presentation never changes
when a fragment is materialized.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from itertools import accumulate, pairwise

from squid_ui.authoring.presentations import SemanticRef
from squid_ui.errors import LayoutInvariantError
from squid_ui.planning.composition import (
    BoundFragment,
    CandidateComposition,
    FragmentCoverage,
    OccurrenceId,
    Placement,
    PlanningContext,
)


@dataclass(frozen=True, slots=True)
class FragmentTree[RenderTargetT, PayloadT]:
    candidate: CandidateComposition[RenderTargetT, PayloadT]
    children: tuple[FragmentTree[RenderTargetT, PayloadT], ...]
    units: tuple[frozenset[SemanticRef], ...]
    legal_ends: tuple[int, ...]
    keep_with_next: bool = False
    slices: dict[tuple[int, int], CandidateComposition[RenderTargetT, PayloadT]] = field(
        default_factory=dict, init=False, repr=False, compare=False
    )
    """Fragments already built. Page searches cut the same subtree many times, mostly whole."""
    _items: list[int] = field(default_factory=list, init=False, repr=False, compare=False)

    @property
    def extent(self) -> int:
        return 1 if self.candidate.offer.region is not None else len(self.units)

    @property
    def items(self) -> list[int]:
        """The number of the item that each unit belongs to. Text split by character is one item."""
        if not self._items:
            self._items.extend(accumulate((a != b for a, b in pairwise(self.units)), initial=0))
        return self._items


def combined_sources(units: Iterable[frozenset[SemanticRef]]) -> frozenset[SemanticRef]:
    """Union the sources of units, which are mostly the same set repeated for each character."""
    return frozenset().union(*set(units))


def fragment_tree[RenderTargetT, PayloadT](
    candidate: CandidateComposition[RenderTargetT, PayloadT], context: PlanningContext
) -> FragmentTree[RenderTargetT, PayloadT]:
    context.work.consume()
    offer = candidate.offer
    children = tuple(fragment_tree(child, context) for child in candidate.children)
    if offer.fragments is not None:
        if children or offer.flow:
            message = "leaf fragment contracts cannot also expose child breaks"
            raise LayoutInvariantError(message)
        leaf_units = offer.fragments.units
        if (origin := offer.occurrence.origin) is not None:
            leaf_units = tuple(
                frozenset(source for ref in unit for source in origin.references(ref)) for unit in leaf_units
            )
        return FragmentTree(candidate, children, leaf_units, offer.fragments.legal_ends, offer.keep_with_next)
    if not offer.flow:
        return FragmentTree(
            candidate,
            children,
            (offer.occurrence.sources,),
            (1,),
            offer.keep_with_next or bool(children and children[-1].keep_with_next),
        )
    units: list[frozenset[SemanticRef]] = []
    ends: list[int] = []
    for child in children:
        context.work.consume()
        child_offer = child.candidate.offer
        if child_offer.occurrence.placement in (Placement.HEADER, Placement.FOOTER):
            continue
        offset = len(units)
        if child_offer.region is not None:
            units.append(child_offer.occurrence.sources)
            ends.append(len(units))
        else:
            units.extend(child.units)
            ends.extend(offset + end for end in child.legal_ends)
        if child.keep_with_next and ends and ends[-1] == len(units):
            ends.pop()
    # keep_with_next at the end has no following content to keep.
    if units and (not ends or ends[-1] != len(units)):
        ends.append(len(units))
    content = [child for child in children if child.candidate.offer.occurrence.placement == Placement.CONTENT]
    keep = offer.keep_with_next or bool(offer.region is None and content and content[-1].keep_with_next)
    return FragmentTree(candidate, children, tuple(units), tuple(ends), keep)


def _repeat[RenderTargetT, PayloadT](
    candidate: CandidateComposition[RenderTargetT, PayloadT],
    suffix: tuple[str, ...],
    context: PlanningContext,
) -> CandidateComposition[RenderTargetT, PayloadT]:
    context.work.consume()
    occurrence = candidate.offer.occurrence
    children = tuple(_repeat(child, suffix, context) for child in candidate.children)
    repeated = replace(
        occurrence,
        identity=OccurrenceId((*occurrence.identity.path, *suffix)),
        fragment=FragmentCoverage(occurrence.identity, 0, 0, frozenset(), occurrence.sources),
    )
    return CandidateComposition(
        replace(candidate.offer, occurrence=repeated, children=tuple(child.offer.occurrence for child in children)),
        children,
    )


def slice_fragment[RenderTargetT, PayloadT](
    node: FragmentTree[RenderTargetT, PayloadT],
    start: int,
    end: int,
    context: PlanningContext,
) -> CandidateComposition[RenderTargetT, PayloadT]:
    """Construct one legal fragment, with explicit placements and source coverage."""
    context.work.consume()
    if (built := node.slices.get((start, end))) is not None:
        return built
    if (
        not (0 <= start <= end <= len(node.units))
        or (start and start not in node.legal_ends)
        or (end and end not in node.legal_ends)
    ):
        message = "fragment must start and end at declared legal boundaries"
        raise LayoutInvariantError(message)
    if start == end and node.units:
        message = "a nonempty region cannot have an empty page"
        raise LayoutInvariantError(message)
    offer = node.candidate.offer
    occurrence = offer.occurrence
    suffix = ("@fragment", str(start), str(end))
    selected: list[CandidateComposition[RenderTargetT, PayloadT]] = []
    payload = offer.payload
    binding = offer.binding
    interaction = offer.interaction
    repeated: frozenset[SemanticRef] = frozenset()
    if offer.fragments is not None:
        sliced = offer.fragments.payload(start, end)
        if isinstance(sliced, BoundFragment):
            payload, binding = sliced.payload, sliced.binding
            interaction = binding is not None
        else:
            payload = sliced
        repeated = offer.fragments.repeated
        if occurrence.origin is not None:
            repeated = frozenset(source for ref in repeated for source in occurrence.origin.references(ref))
    elif offer.flow:
        offset = 0
        for child in node.children:
            context.work.consume()
            child_offer = child.candidate.offer
            if child_offer.occurrence.placement in (Placement.HEADER, Placement.FOOTER):
                selected.append(_repeat(child.candidate, suffix, context))
                continue
            child_end = offset + child.extent
            if start < child_end and end > offset:
                if child_offer.region is not None:
                    selected.append(child.candidate)
                else:
                    selected.append(
                        slice_fragment(child, max(0, start - offset), min(child.extent, end - offset), context)
                    )
            elif child.extent == 0 and start <= offset <= end:
                selected.append(slice_fragment(child, 0, 0, context))
            offset = child_end
    else:
        selected.extend(node.candidate.children)
    sources = combined_sources(node.units[start:end])
    placed = replace(
        occurrence,
        identity=OccurrenceId((*occurrence.identity.path, *suffix)),
        fragment=FragmentCoverage(occurrence.identity, start, end, sources, repeated, page=offer.region is not None),
    )
    fragment = node.slices[start, end] = CandidateComposition(
        replace(
            offer,
            occurrence=placed,
            payload=payload,
            binding=binding,
            interaction=interaction,
            children=tuple(child.offer.occurrence for child in selected),
            region=None,
        ),
        tuple(selected),
    )
    return fragment
