"""Rank literal matches ahead of fuzzy matches.

For example, `sea` ranks `Seamless` (a prefix) ahead of `Super Seamless`
(a word prefix). Fuzzy scores only order candidates with no literal match.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import IntEnum
from itertools import islice

from rapidfuzz import fuzz

from squid.core.suggestions.domain import Suggestion
from squid.core.versions.domain import Edition

FUZZY_SCORE_CUTOFF = 60.0
"""Minimum WRatio score accepted when no literal match exists."""

_WORD_BOUNDARY = re.compile(r"[\W_]+")


class MatchTier(IntEnum):
    """How literally a candidate matched, ordered worst to best."""

    FUZZY = 0
    SUBSTRING = 1
    WORD_PREFIX = 2
    PREFIX = 3
    EXACT = 4


@dataclass(frozen=True, slots=True)
class Candidate:
    """A suggestion together with every string a query may match it on."""

    suggestion: Suggestion
    terms: tuple[str, ...] = field(default=())
    priority: int = 0

    @classmethod
    def create(
        cls,
        value: str,
        label: str | None = None,
        *,
        description: str | None = None,
        kind: str = "",
        terms: tuple[str, ...] = (),
        priority: int = 0,
        value_type: str | None = None,
        build_count: int | None = None,
        edition: Edition | None = None,
        restriction_type: str | None = None,
        applies_to: tuple[str, ...] = (),
    ) -> Candidate:
        """Build a candidate, matched on `terms` when given and on its label and value otherwise."""
        suggestion = Suggestion(
            value=value,
            label=label or value,
            description=description,
            kind=kind,
            value_type=value_type,
            build_count=build_count,
            edition=edition,
            restriction_type=restriction_type,
            applies_to=applies_to,
        )
        return cls(suggestion, terms, priority)

    def match_terms(self) -> tuple[str, ...]:
        """Return the strings to match, defaulting to the label and value."""
        if self.terms:
            return self.terms
        if self.suggestion.value == self.suggestion.label:
            return (self.suggestion.label,)
        return (self.suggestion.label, self.suggestion.value)


def rank(query: str, candidates: Iterable[Candidate], *, limit: int) -> tuple[Suggestion, ...]:
    """Order candidates by how well they complete `query` and take the best `limit`.

    Match tiers, from strongest to weakest, are exact, prefix, word prefix,
    substring, and fuzzy. Comparisons strip whitespace and ignore case. Within
    a tier, higher scores come first, followed by labels in casefolded order.
    Remaining ties preserve the input order.

    An empty query keeps the provider's order. Nonpositive limits return no items.
    """
    if limit <= 0:
        return ()
    normalized = _fold(query)
    if not normalized:
        return tuple(item.suggestion for item in islice(candidates, limit))

    scored: list[tuple[int, float, int, str, Suggestion]] = []
    literal_count = 0
    for item in candidates:
        # Once the page is full of literal matches, no fuzzy score can enter it.
        best = _best_match(normalized, item.match_terms(), fuzzy=literal_count < limit)
        if best is None:
            continue
        tier, score = best
        if tier != MatchTier.FUZZY:
            literal_count += 1
        # Negated so a plain ascending sort puts the strongest match first, while the label
        # tie-break stays ascending and keeps equal-scoring results in a stable, readable order.
        scored.append((-tier, -score, -item.priority, item.suggestion.label.casefold(), item.suggestion))
    scored.sort(key=lambda entry: entry[:4])
    return tuple(entry[4] for entry in scored[:limit])


def _best_match(query: str, terms: tuple[str, ...], *, fuzzy: bool) -> tuple[MatchTier, float] | None:
    best = MatchTier.FUZZY
    score = 0.0
    for raw in terms:
        term = _fold(raw)
        if term == query:
            return MatchTier.EXACT, 100.0
        if best == MatchTier.PREFIX:
            continue
        if term.startswith(query):
            best = MatchTier.PREFIX
        elif query in term:
            if best != MatchTier.WORD_PREFIX:
                best = (
                    MatchTier.WORD_PREFIX
                    if any(word.startswith(query) for word in _WORD_BOUNDARY.split(term))
                    else MatchTier.SUBSTRING
                )
        elif fuzzy and best == MatchTier.FUZZY and term:
            score = max(score, fuzz.WRatio(query, term, score_cutoff=FUZZY_SCORE_CUTOFF))
    if best != MatchTier.FUZZY:
        return best, 100.0
    if score >= FUZZY_SCORE_CUTOFF:
        return best, score
    return None


def _fold(value: str) -> str:
    return value.strip().casefold()
