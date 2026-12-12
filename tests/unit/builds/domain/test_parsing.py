"""Build value parsing tests."""

import json

import pytest

from squid import PROJECT_ROOT
from squid.core.builds.domain import parse_time_string

_DURATION_FIXTURE = PROJECT_ROOT / "contracts" / "fixtures" / "duration-cases.json"
_DURATION_CASES = json.loads(_DURATION_FIXTURE.read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    ("time_string", "expected"),
    [(case["input"], case["ticks"]) for case in _DURATION_CASES["core"] + _DURATION_CASES["python_only"]]
    + [(case["input"], case["python_ticks"]) for case in _DURATION_CASES["client_rejects"]],
)
def test_parse_time_string_matches_shared_duration_fixture(time_string: str, expected: int | None) -> None:
    """Shared cases keep server parsing aligned with client duration inputs."""
    assert parse_time_string(time_string) == expected
