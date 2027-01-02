"""Creator names use Unicode normalization and case folding."""

# ruff: noqa: RUF001  Confusable and compatibility characters are the subject
# matter here: they are the inputs whose folding this file exists to pin.

import pytest

from squid.core.creators.domain.names import fold_creator_name


@pytest.mark.parametrize(
    ("left", "right"),
    [
        pytest.param("ΣΣ", "Σς", id="sigma-forms"),
        pytest.param("Straße", "Strasse", id="eszett-expansion"),
        pytest.param("Ａlice", "alice", id="fullwidth"),
        pytest.param("Bob", " BOB ", id="case-and-space"),
    ],
)
def test_names_that_are_one_creator(left: str, right: str) -> None:
    assert fold_creator_name(left) == fold_creator_name(right)
