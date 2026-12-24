"""Round trips for human-entered build facts and catalogue queries."""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from hypothesis import given
from hypothesis import strategies as st

from squid.core.builds.application.input import parse_build_ticks
from squid.core.builds.domain.completion import CompletionDate
from squid.core.search.application import QuerySyntaxError, SearchQueryParser
from squid.core.search.application.completion import render_value
from squid.core.search.domain import FieldExpression
from squid.core.versions.domain import MinecraftVersion, parse_version_string
from squid.core.versions.errors import InvalidVersionError

clauses = st.one_of(
    st.sampled_from(["door", '"piston extender"', "ドア", "width:[1 TO 5]"]),
    st.integers(0, 1024).map("width>={}".format),
    st.sampled_from(["NOT door", "width IS SET", "restriction:any(flush,seamless)", "opening_time<1.25s"]),
)
queries = st.recursive(
    clauses,
    lambda child: st.tuples(child, st.sampled_from([" AND ", " OR ", " "]), child).map(
        lambda parts: "(" + "".join(parts) + ")"
    ),
    max_leaves=8,
)


@given(queries)
def test_search_normalization_preserves_expression(source: str) -> None:
    parser = SearchQueryParser()
    query = parser.parse(source)
    assert parser.parse(query.normalized).expression == query.expression


@given(st.text())
def test_freeform_search(source: str) -> None:
    parser = SearchQueryParser()
    try:
        query = parser.parse(source)
    except QuerySyntaxError:
        return
    else:
        assert parser.parse(query.normalized).expression == query.expression


release_numbers = st.integers(0, 32767)


@given(
    edition=st.sampled_from(["", "Java", "JAVA", "Bedrock", "bedrock"]),
    major=release_numbers,
    minor=release_numbers,
    patch=st.one_of(st.none(), release_numbers),
    padding=st.sampled_from(["", " ", "!"]),
)
def test_version_defaults_and_spelling(edition: str, major: int, minor: int, patch: int | None, padding: str) -> None:
    release = f"{major}.{minor}" if patch is None else f"{major}.{minor}.{patch}"
    expected = "Bedrock" if edition.lower() == "bedrock" else "Java"
    version = MinecraftVersion.parse(f"{padding}{edition} {release}{padding}")
    assert version == MinecraftVersion(expected, major, minor, patch or 0)
    assert MinecraftVersion.parse(str(version)) == version


@given(st.text())
def test_freeform_version(source: str) -> None:
    try:
        version = parse_version_string(source)
    except InvalidVersionError:
        return
    assert parse_version_string(str(MinecraftVersion(*version))) == version


@given(
    release_numbers, release_numbers, st.one_of(st.none(), release_numbers), st.one_of(st.none(), st.integers(0, 99))
)
def test_beta_versions_keep_the_historical_label(
    major: int, minor: int, patch: int | None, revision: int | None
) -> None:
    label = f"Beta {major}.{minor}"
    if patch is not None:
        label += f".{patch}"
    if revision is not None:
        label += f"_{revision:02}"
    version = MinecraftVersion.parse(label)
    assert str(version) == f"Java {label}"
    assert MinecraftVersion.parse(str(version)) == version
    assert version.number_key == (False, major, minor, patch or 0, revision or 0)


@given(st.dates(), st.integers(1, 3))
def test_completion_dates_keep_their_precision(day: date, precision: int) -> None:
    source = day.isoformat()[: (4, 7, 10)[precision - 1]]
    parsed = CompletionDate.parse(source)
    assert parsed == CompletionDate(
        day.year, day.month if precision >= 2 else None, day.day if precision == 3 else None
    )
    assert str(parsed) == source


@given(st.datetimes(), st.integers(-840, 840))
def test_timestamp_ranges_keep_time_and_offset(when: datetime, offset: int) -> None:
    timestamp = when.replace(tzinfo=timezone(timedelta(minutes=offset))).isoformat()
    parser = SearchQueryParser()
    query = parser.parse(f"completion_date:[{timestamp} TO {timestamp}]")
    assert parser.parse(query.normalized) == query


@given(st.integers(0, 2**31 - 1))
def test_tick_measurements_agree_across_form_and_search(ticks: int) -> None:
    parser = SearchQueryParser()
    seconds = f"{Decimal(ticks) / 20:f}s"
    assert parse_build_ticks(f"{Decimal(ticks) / 2:f}rt") == ticks
    assert parse_build_ticks(seconds) == ticks
    query = parser.parse(f"opening_time:{seconds}")
    assert query.expression == parser.parse(f"opening_time:{ticks}gt").expression
    assert parser.parse(query.normalized) == query


@given(
    st.one_of(
        st.sampled_from(["AND", "or", "Not", "TO", "?", "~", "*", "^"]),
        st.text(st.characters(exclude_characters="\0"), max_size=100),
    ),
    st.booleans(),
)
def test_completed_field_values_stay_one_literal(value: str, quoted: bool) -> None:
    parser = SearchQueryParser()
    query = parser.parse(f"creator:{render_value(value, quoted=quoted)}")
    assert isinstance(query.expression, FieldExpression)
    assert query.expression.value == value
    assert parser.parse(query.normalized) == query
