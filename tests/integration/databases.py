"""Isolated PostgreSQL databases for tests that commit or run migrations."""

from collections.abc import Generator
from contextlib import closing, contextmanager
from uuid import uuid4

import psycopg2
from psycopg2 import sql
from testcontainers.postgres import PostgresContainer


@contextmanager
def temporary_database(container: PostgresContainer, *, template: str | None = None) -> Generator[str]:
    """Create an empty database or clone the database at the given template URL."""
    admin_url = container.get_connection_url(driver="psycopg2")
    name = f"redstone_squid_{uuid4().hex}"
    database = sql.Identifier(name)
    source = sql.Identifier(template.rsplit("/", 1)[1] if template else "template1")
    with closing(psycopg2.connect(admin_url.replace("postgresql+psycopg2://", "postgresql://"))) as connection:
        connection.autocommit = True
        with connection.cursor() as cursor:
            cursor.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(database, source))
        try:
            yield admin_url.rsplit("/", 1)[0] + f"/{name}"
        finally:
            with connection.cursor() as cursor:
                cursor.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(database))
