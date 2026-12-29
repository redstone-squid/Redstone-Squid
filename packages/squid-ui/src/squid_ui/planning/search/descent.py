"""Find a good layout quickly when several choices compete for the same space."""

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from math import inf

from squid_ui.planning.allocation_policy import dense_ranks
from squid_ui.planning.composition import (
    OccurrenceId,
    OfferDiscovery,
    PlanningContext,
    RealizationOffer,
    SemanticOccurrence,
)

type Choices[R, P] = tuple[tuple[RealizationOffer[R, P], int], ...]


@dataclass(frozen=True, slots=True)
class _Ladder:
    """The ranks of one occurrence's allowed offers, from the best to the most compact."""

    ranks: tuple[int, ...]
    importance: float

    def step(self, rank: int) -> int:
        """The last step that gives up no more than `rank`, or the best offer if every step does."""
        return max((index for index, value in enumerate(self.ranks) if value <= rank), default=0)


class Descent[R, P]:
    """Start with every choice at its most compact, then give space back to the most important first.

    Within one importance, the worst-off choice improves as far as it can before the others use
    what is left. This follows `compare_preferences`, but takes one measurement per bisection step
    instead of trying every combination. It assumes that a less preferred offer is no larger. When
    that is false the layout still fits, but may not be the best one.
    """

    def __init__(
        self,
        root: SemanticOccurrence[R],
        fits: Callable[[Choices[R, P]], bool],
        discover: Callable[[SemanticOccurrence[R]], OfferDiscovery[R, P]],
        context: PlanningContext,
    ) -> None:
        self.root = root
        self.fits = fits
        self.discover = discover
        self.context = context
        self.allowed: dict[int, Choices[R, P]] = {}
        self.ladders: dict[OccurrenceId, _Ladder] = {}
        self.steps: dict[OccurrenceId, int] = {}
        """How far down its ladder each choice is in the best layout so far."""

    def _allowed(self, occurrence: SemanticOccurrence[R]) -> Choices[R, P]:
        """The offers that could appear in some layout, best first."""
        # Discovery keeps the occurrence alive, so its identity stays unique.
        if (known := self.allowed.get(id(occurrence))) is not None:
            return known
        offers = self.discover(occurrence).offers
        self.context.work.consume(len(offers))
        ranks = dense_ranks(tuple(offer.preference for offer in offers))
        allowed = tuple(
            sorted(
                (
                    (offer, rank)
                    for offer, rank in zip(offers, ranks, strict=True)
                    if not (
                        offer.rejections or self.context.forbids(offer.effects) or offer.atomic_violations(self.context)
                    )
                ),
                key=lambda entry: (entry[1], entry[0].key),
            )
        )
        self.allowed[id(occurrence)] = allowed
        return allowed

    def _assemble(self, steps: dict[OccurrenceId, int]) -> Choices[R, P] | None:
        """Pick an offer for every occurrence, the most compact one where `steps` does not say."""
        choices: list[tuple[RealizationOffer[R, P], int]] = []
        pending = [self.root]
        while pending:
            occurrence = pending.pop()
            self.context.work.consume()
            allowed = self._allowed(occurrence)
            if not allowed:
                return None
            identity, last = occurrence.identity, len(allowed) - 1
            if last and identity not in self.ladders:
                priority = allowed[0][0].preference_priority
                # An unscoped choice counts towards the whole document, which is compared first.
                importance = inf if priority is None else priority
                self.ladders[identity] = _Ladder(tuple(rank for _, rank in allowed), importance)
                self.steps[identity] = last
            offer, rank = allowed[min(steps.get(identity, last), last)]
            choices.append((offer, rank))
            pending.extend(reversed(offer.children))
        return tuple(choices)

    def _try(self, steps: dict[OccurrenceId, int]) -> bool:
        choices = self._assemble(steps)
        if choices is None or not self.fits(choices):
            return False
        self.steps |= steps
        return True

    def _lower(self, highest: int, steps: Callable[[int], dict[OccurrenceId, int]]) -> None:
        """Bisect for the smallest value below `highest` whose steps fit."""
        low = 0
        while low < highest:
            middle = (low + highest) // 2
            if self._try(steps(middle)):
                highest = middle
            else:
                low = middle + 1

    def run(self) -> bool:
        """Return whether there was a choice to make and a layout that fits."""
        if not self._try({}) or not self.ladders:
            return False
        done: set[float] = set()
        # Improving one choice can reveal others, so look for the next importance each time.
        while pending := {ladder.importance for ladder in self.ladders.values()} - done:
            importance = max(pending)
            done.add(importance)
            self._improve([identity for identity, ladder in self.ladders.items() if ladder.importance == importance])
        return True

    def _improve(self, tier: list[OccurrenceId]) -> None:
        """Share the free space between equally important choices."""

        def worst() -> int:
            return max(self.ladders[identity].ranks[self.steps[identity]] for identity in tier)

        def capped(rank: int, count: int) -> dict[OccurrenceId, int]:
            return self.steps | {
                identity: min(self.steps[identity], self.ladders[identity].step(rank)) for identity in tier[:count]
            }

        self._lower(worst(), lambda rank: capped(rank, len(tier)))
        if (rank := worst()) > 0:
            # Improve as many as possible by one rank before any improves further.
            self._lower(len(tier), lambda skipped: capped(rank - 1, len(tier) - skipped))
        for identity in tier:
            self._lower(self.steps[identity], partial(self._with_step, identity))

    def _with_step(self, identity: OccurrenceId, step: int) -> dict[OccurrenceId, int]:
        return self.steps | {identity: step}
