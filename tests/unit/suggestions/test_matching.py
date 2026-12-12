"""Shared suggestion ranking tests."""

from squid.core.suggestions.application.matching import Candidate, rank
from squid.core.suggestions.domain import Suggestion

RESTRICTIONS = [
    Candidate.create("seamless", "Seamless"),
    Candidate.create("semi_seamless", "Semi-Seamless"),
    Candidate.create("full_lamp", "Full Lamp"),
    Candidate.create("flush", "Flush"),
    Candidate.create("skydoor", "Skydoor"),
]


def labels(suggestions: tuple[Suggestion, ...]) -> list[str]:
    return [item.label for item in suggestions]


def test_prefix_outranks_word_prefix() -> None:
    assert labels(rank("sea", RESTRICTIONS, limit=5)) == ["Seamless", "Semi-Seamless"]


def test_fuzzy_matches_a_typo_that_matches_nothing_literally() -> None:
    assert labels(rank("flsh", RESTRICTIONS, limit=5)) == ["Flush"]


def test_exact_match_leads_even_when_another_candidate_shares_the_prefix() -> None:
    candidates = [Candidate.create("door_frame", "Door Frame"), Candidate.create("door", "Door")]
    assert labels(rank("door", candidates, limit=5)) == ["Door", "Door Frame"]


def test_unrelated_query_returns_nothing() -> None:
    assert rank("zzzzz", RESTRICTIONS, limit=5) == ()


def test_aliases_match_but_the_canonical_label_is_returned() -> None:
    aliased = [Candidate(Suggestion("seamless", "Seamless"), terms=("Seamless", "flush lamp"))]
    assert labels(rank("flush lamp", aliased, limit=5)) == ["Seamless"]
