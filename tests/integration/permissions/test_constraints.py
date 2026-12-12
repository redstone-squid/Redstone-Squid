"""Permission constraints reject invalid writes made directly through SQL, bypassing service validation."""

from collections.abc import Iterator

import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import DBAPIError


@pytest.fixture
def migrated_engine(migrated_database_url: str) -> Iterator[Engine]:
    engine = create_engine(migrated_database_url)
    try:
        yield engine
    finally:
        engine.dispose()


def _account(connection) -> int:
    return connection.execute(text("INSERT INTO accounts DEFAULT VALUES RETURNING id")).scalar_one()


def test_a_role_from_one_guild_cannot_carry_authority_into_another(migrated_engine) -> None:
    with migrated_engine.begin() as connection, pytest.raises(DBAPIError, match="role_subject_stays_home"):
        connection.execute(
            text(
                "INSERT INTO permission_grants (pattern, effect, subject_role_id, subject_guild_id, scope_guild_id) "
                "VALUES ('settings.server.edit', 1, 42, 100, 200)"
            )
        )


def test_a_rule_needs_exactly_one_subject(migrated_engine) -> None:
    with migrated_engine.begin() as connection:
        account_id = _account(connection)
    with migrated_engine.begin() as connection, pytest.raises(DBAPIError, match="one_subject"):
        connection.execute(
            text(
                "INSERT INTO permission_grants (pattern, effect, subject_account_id, subject_role_id, subject_guild_id)"
                " VALUES ('settings.**', 1, :account_id, 42, 100)"
            ),
            {"account_id": account_id},
        )


def test_a_duplicate_rule_is_refused(migrated_engine) -> None:
    """A subject cannot have two global rules for the same pattern, even with different effects.

    NULLS NOT DISTINCT treats their absent guild scopes as equal for the unique constraint.
    """
    with migrated_engine.begin() as connection:
        account_id = _account(connection)
        connection.execute(
            text("INSERT INTO permission_grants (pattern, effect, subject_account_id) VALUES ('build.**', 1, :id)"),
            {"id": account_id},
        )
    with migrated_engine.begin() as connection, pytest.raises(DBAPIError, match="permission_grants_account_unique"):
        connection.execute(
            text("INSERT INTO permission_grants (pattern, effect, subject_account_id) VALUES ('build.**', -1, :id)"),
            {"id": account_id},
        )


def test_a_builtin_role_cannot_be_scoped_to_a_guild(migrated_engine) -> None:
    with migrated_engine.begin() as connection, pytest.raises(DBAPIError, match="builtin_is_global"):
        connection.execute(
            text(
                "INSERT INTO permission_roles (slug, name, guild_id, builtin_key) "
                "VALUES ('rogue', 'Rogue', 100, 'rogue')"
            )
        )
