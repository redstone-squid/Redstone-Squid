"""Pattern grammar, matching and specificity."""

import pytest
from hypothesis import given

from squid.core.permissions.domain import CATALOGUE, InvalidPatternError, Pattern

from .strategies import patterns


@pytest.mark.parametrize(
    ("pattern", "node", "expected"),
    [
        ("build.submission.approve", "build.submission.reject", False),
        ("build.*", "build.submission.approve", False),
        ("build.*.approve", "build.submission.approve", True),
        ("build.**", "build.submission.approve", True),
        ("@destructive", "record.entry.rebuild", True),
    ],
)
def test_matching_examples(pattern: str, node: str, expected: bool) -> None:
    assert Pattern.parse(pattern).matches(CATALOGUE[node]) is expected


@pytest.mark.parametrize(
    "raw",
    ["", "build..submission", "build.**.approve"],
)
def test_malformed_patterns_are_rejected(raw: str) -> None:
    with pytest.raises(InvalidPatternError):
        Pattern.parse(raw)


def test_specificity_orders_the_documented_example() -> None:
    ordered = [
        "build.submission.approve",
        "build.*.approve",
        "build.*",
        "build.**",
        "@moderation",
        "**",
    ]
    specificities = [Pattern.parse(raw).specificity for raw in ordered]

    assert specificities == sorted(specificities, reverse=True)
    assert len(set(specificities)) == len(specificities)


@given(raw=patterns())
def test_expansion_agrees_with_matching(raw: str) -> None:
    parsed = Pattern.parse(raw)
    expanded = CATALOGUE.expand(raw)

    assert expanded == {node for node in CATALOGUE.values() if parsed.matches(node)}
