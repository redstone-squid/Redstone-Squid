"""Check creator name normalization and uniqueness in PostgreSQL."""

# ruff: noqa: RUF001  Confusable and compatibility characters are the subject
# matter here: they are the inputs whose folding this file exists to pin.

from functools import partial

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import CreditedNameEntry
from squid.core.unit_of_work import UnitOfWorkFactory
from tests.support.creator_credits import publish_credits
from tests.support.database import TEST_WORKER
from tests.support.unit_of_work import transact


@pytest.fixture
def repository(migrated_session_factory: async_sessionmaker[AsyncSession]) -> UnitOfWorkFactory[SqlAlchemyUnitOfWork]:
    return partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER, verification_code_pepper="pepper")


async def _stored_fold(session_factory: async_sessionmaker[AsyncSession], name: str) -> str | None:
    async with session_factory() as session:
        return await session.scalar(select(CreditedNameEntry.normalized_name).where(CreditedNameEntry.name == name))


async def test_updating_the_name_refolds(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """`_refold_on_name_change` keeps the fold in step if a display spelling is corrected.

    A column-level `onupdate` cannot do this job: it would also fire for the claim updates,
    which never mention `name` at all.
    """
    async with migrated_session_factory.begin() as session:
        session.add(CreditedNameEntry(name="Bob"))
    async with migrated_session_factory.begin() as session:
        alias = await session.scalar(select(CreditedNameEntry).where(CreditedNameEntry.name == "Bob"))
        assert alias is not None
        alias.name = "Straße"

    assert await _stored_fold(migrated_session_factory, "Straße") == "strasse"


async def test_check_constraint_rejects_an_unfolded_raw_write(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """The one guard left for writers that bypass SQLAlchemy's default entirely."""
    async with migrated_session_factory() as session:
        with pytest.raises(IntegrityError, match="credited_names_normalized_name_folded"):
            await session.execute(text("INSERT INTO credited_names (name, normalized_name) VALUES ('Bob', 'Bob')"))


async def test_names_that_only_casefold_unifies_are_one_creator(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Greek sigma variants share a casefolded key and therefore collide at the unique index."""
    await publish_credits(migrated_session_factory, ["ΣΣ"])
    async with migrated_session_factory() as session:
        session.add(CreditedNameEntry(name="Σς"))
        with pytest.raises(IntegrityError):
            await session.commit()

    # Lookup must use the same folding as insertion and uniqueness checks.
    for spelling in ("ΣΣ", "Σς", "σσ"):
        alias = await transact(repository, lambda uow, spelling=spelling: uow.accounts.get_alias_by_name(spelling))
        assert alias is not None, f"{spelling!r} did not resolve"
        assert alias.name == "ΣΣ"
