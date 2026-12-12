"""PostgreSQL search predicate compiler tests."""

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from squid.core.search.application import SearchQueryParser
from squid.core.search.application.fields import FieldRegistry
from squid.core.search.domain import SearchRequest, SearchScope
from squid.core.search.domain.fields import FieldDefinition, FieldType
from squid.core.search.domain.text import TermExpansion
from squid.core.search.infrastructure.compiler import compile_query
from squid.core.search.infrastructure.repository import PostgresSearchBackend

_EXACT = TermExpansion()


def _compile(query: str, expansion: TermExpansion = _EXACT) -> tuple[str, dict[str, object]]:
    expression = compile_query(SearchQueryParser().parse(query), expansion)
    compiled = expression.compile(dialect=postgresql.dialect())
    return str(compiled), dict(compiled.params)


def test_compiler_preserves_full_boolean_semantics_with_bound_values() -> None:
    sql, parameters = _compile('door OR (status:approved NOT title:"slow door")')

    assert "search_documents.search_vector @@ CAST" in sql
    assert "search_values.term_vector @@ CAST" in sql
    assert "NOT" in sql
    assert {"('door')", "approved", "'slow' <-> 'door'"}.issubset(set(parameters.values()))
    assert "slow" not in sql


def test_words_match_close_spellings_but_phrases_and_negations_do_not() -> None:
    expansion = TermExpansion({"glass": frozenset({"glas"}), "door": frozenset({"dor"})})

    _, parameters = _compile('glass "glass door" NOT door', expansion)

    assert {"('glas' | 'glass')", "'glass' <-> 'door'", "('door')"} <= set(parameters.values())


def test_text_without_terms_constrains_nothing() -> None:
    sql, _ = _compile("🤖")

    assert sql == "true"


def test_compiler_uses_typed_value_exists_for_numeric_range() -> None:
    sql, parameters = _compile("volume:[10 TO 20]")

    assert "EXISTS" in sql
    assert "search_values.numeric_value BETWEEN" in sql
    assert "search_values.field_name" in sql
    assert "volume" in parameters.values()
    assert "10" in {str(value) for value in parameters.values()}
    assert "20" in {str(value) for value in parameters.values()}


def test_compiler_uses_typed_value_exists_for_timestamp_comparison() -> None:
    sql, parameters = _compile("completion_at>=2026-07-30")

    assert "search_values.timestamp_value >=" in sql
    assert "completion_at" in parameters.values()


def test_keywords_compare_whole_normalized_values() -> None:
    sql, parameters = _compile('kind:door restriction:"  NO   Óbservers  "')

    assert "WITH RECURSIVE" in sql
    assert "search_values.normalized_text" in sql
    assert {"kind", "door", "restriction", "no observers"}.issubset(set(parameters.values()))


def test_compiler_treats_injection_text_as_a_bound_value() -> None:
    value = "door'); DROP TABLE builds; --"
    sql, parameters = _compile(f'title:"{value}"')

    assert "DROP TABLE" not in sql
    assert "'door' <-> 'drop' <-> 'table' <-> 'builds'" in parameters.values()


def test_backend_predicate_defaults_builds_to_confirmed() -> None:
    parser = SearchQueryParser()
    backend = PostgresSearchBackend(unused_session)
    request = SearchRequest("door", scope=SearchScope.BUILDS)

    compiled = backend.compile_predicate(request, parser.parse(request.query)).compile(dialect=postgresql.dialect())

    assert "search_documents.resource_kind" in str(compiled)
    assert "search_documents.status" in str(compiled)
    assert ["approved"] in compiled.params.values()


def test_explicit_status_cannot_override_confirmed_visibility_default() -> None:
    parser = SearchQueryParser()
    backend = PostgresSearchBackend(unused_session)
    request = SearchRequest("status:rejected", scope=SearchScope.BUILDS)

    compiled = backend.compile_predicate(request, parser.parse(request.query)).compile(dialect=postgresql.dialect())

    assert "rejected" in compiled.params.values()
    assert ["approved"] in compiled.params.values()


def test_explicit_visibility_policy_is_applied_independently_of_query() -> None:
    parser = SearchQueryParser()
    backend = PostgresSearchBackend(unused_session)
    request = SearchRequest(
        "status:rejected",
        scope=SearchScope.BUILDS,
        visible_statuses=frozenset({"pending", "approved"}),
    )

    compiled = backend.compile_predicate(request, parser.parse(request.query)).compile(dialect=postgresql.dialect())

    parameters = compiled.params.values()
    assert "rejected" in parameters
    assert any(set(value) == {"pending", "approved"} for value in parameters if isinstance(value, list))


def unused_session() -> AsyncSession:
    raise AssertionError("Query compilation must not execute SQL.")


@pytest.mark.parametrize("field", ["door_width", "door_height", "door_depth"])
@pytest.mark.parametrize("predicate", [":3", ">=3", ":[3 TO 5]"])
def test_door_dimensions_compile_to_numeric_filters(field: str, predicate: str) -> None:
    sql, parameters = _compile(f"{field}{predicate}")

    assert "search_values.numeric_value" in sql
    assert field in parameters.values()
    assert "3" in {str(value) for value in parameters.values()}


@pytest.mark.parametrize("value", ["true", "false"])
def test_boolean_tag_equality_compiles_without_ordering_comparisons(value: str) -> None:
    field = FieldDefinition("flush", FieldType.BOOLEAN, storage_name="tag:42")
    query = SearchQueryParser(FieldRegistry([field])).parse(f"flush:{value}")

    compiled = compile_query(query, _EXACT).compile(dialect=postgresql.dialect())

    assert f"search_values.boolean_value = {value}" in str(compiled)
    assert "tag:42" in compiled.params.values()
