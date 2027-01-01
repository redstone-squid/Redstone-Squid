"""Score the same occurrences that the result will highlight."""

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from math import log1p

from squid.core.search.application.fields import DEFAULT_FIELD_REGISTRY
from squid.core.search.application.query_analysis import analyze
from squid.core.search.domain import FreeTextWeight, SearchEvidence


class RankingBranch(StrEnum):
    """Where the candidate came from, retained for grouping and record ordering."""

    BUILD_ID = "build_id"
    RECORD_TITLE = "record_title"
    EXACT = "exact"
    FULL_TEXT = "full_text"
    SEMANTIC = "semantic"


@dataclass(frozen=True, slots=True)
class RankedCandidate:
    document_id: int
    score: float
    branches: tuple[RankingBranch, ...] = ()


# Weight and reference length in positional units. Fixed lengths keep short
# fields stable when a translation or a long description enters the corpus.
_FIELD_WEIGHTS = {
    FreeTextWeight.A: (3.0, 6),
    FreeTextWeight.B: (2.0, 3),
    FreeTextWeight.C: (1.8, 2),
    FreeTextWeight.D: (1.0, 24),
}


@dataclass(frozen=True, slots=True)
class Relevance:
    """BM25F variant with one contribution per clue and a discount for missing clues.

    Use the best spelling in each field. Translations and repeated aliases of
    one label cannot increase its frequency. Additional fields corroborate a
    match but contribute less than finding a different word.
    """

    weights: Mapping[str, float]

    @classmethod
    def from_counts(cls, total: int, frequencies: Mapping[str, int]) -> Relevance:
        # Count the union of a word's alternatives. A typo with no literal
        # occurrences shouldn't outweigh every other word in the query.
        return cls({word: 1 + log1p((total - count + 0.5) / (count + 0.5)) for word, count in frequencies.items()})

    def score(self, evidence: SearchEvidence, *, semantic: float = 0.0) -> float:
        by_word: dict[str, dict[str, float]] = defaultdict(dict)
        order: dict[tuple[str, str], dict[str, int]] = defaultdict(dict)
        for match in evidence.matches:
            if not match.spans:
                continue
            field = DEFAULT_FIELD_REGISTRY.stored(match.field)
            if field is None or field.free_text is None:
                continue
            words = analyze(match.query_term or match.text).clues
            weight, reference = _FIELD_WEIGHTS[field.free_text]
            length = len(analyze(match.text).terms)
            occurrences = len(match.spans) if len(words) == 1 else 1
            frequency = weight * occurrences / (0.65 + 0.35 * length / reference)
            whole = match.spans[0] == (0, len(match.text))
            # Saturate within each field before applying spelling quality.
            strength = frequency / (1.2 + frequency) * match.quality**2
            if match.method == "fuzzy":
                strength *= 0.6
            elif whole and match.method != "prefix":
                strength *= 1.25
            for word in words:
                if word not in self.weights:
                    continue
                group = by_word[word]
                group[match.field] = max(group.get(match.field, 0.0), strength)
                if len(self.weights) > 1:
                    order[match.field, match.text].setdefault(word, match.spans[0][0])
        score = 0.0
        for word, fields in by_word.items():
            best = max(fields.values())
            support = min(best * 0.15, 0.1 * (sum(fields.values()) - best))
            score += self.weights[word] * (best + support)
        total = sum(self.weights.values()) or 1.0
        coverage = sum(self.weights[word] for word in by_word) / total
        # A multi-word heading in query order is stronger than scattered mentions.
        bonus = 0.0
        for positions in order.values():
            if len(positions) == len(self.weights):
                starts = [positions[word] for word in self.weights]
                if starts == sorted(set(starts)):
                    bonus = 0.15
                    break
        return score / total * coverage**1.5 * (1 + bonus + 0.15 * max(semantic, 0.0))
