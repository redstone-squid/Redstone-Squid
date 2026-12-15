"""Relevance depends on distinct clues and field evidence."""

from squid.core.search.application.ranking import Relevance
from squid.core.search.domain import FieldMatch, SearchEvidence


def test_a_rare_creator_outweighs_a_repeated_common_word() -> None:
    ranker = Relevance.from_counts(10_000, {"luminos": 3, "door": 9_000})
    creator = FieldMatch("creator", "Luminos", ((0, 7),))
    title = FieldMatch("title", "Door", ((0, 4),))
    repeated = FieldMatch("description", "door door door", ((0, 4), (5, 9), (10, 14)), query_term="door")

    both = ranker.score(SearchEvidence((title, creator)))
    assert both > ranker.score(SearchEvidence((creator,))) > ranker.score(SearchEvidence((title, repeated)))
    assert both == ranker.score(SearchEvidence((title, creator, creator)))
