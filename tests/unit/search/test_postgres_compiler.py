"""PostgreSQL search predicate compiler tests."""

from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from squid.core.search.application import SearchQueryParser
from squid.core.search.domain import SearchRequest, SearchScope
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
    assert {"('door')", "approved", "'slow' <1> 'door'"}.issubset(set(parameters.values()))
    assert "slow" not in sql


def test_compiler_uses_typed_value_exists_for_numeric_range() -> None:
    sql, parameters = _compile("volume:[10 TO 20]")

    assert "EXISTS" in sql
    assert "search_values.numeric_value >=" in sql
    assert "search_values.numeric_value <=" in sql
    assert "search_values.field_name" in sql
    assert "volume" in parameters.values()
    assert "10" in {str(value) for value in parameters.values()}
    assert "20" in {str(value) for value in parameters.values()}


def test_compiler_treats_injection_text_as_a_bound_value() -> None:
    value = "door'); DROP TABLE builds; --"
    sql, parameters = _compile(f'title:"{value}"')

    assert "DROP TABLE" not in sql
    assert "'door' <1> 'drop' <1> 'table' <1> 'builds'" in parameters.values()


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
