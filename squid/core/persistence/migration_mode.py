"""Report whether the serving release can stay up during an upgrade."""

import sys

from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, make_url

from squid.config import load_database_config


def migration_mode() -> str:
    scripts = ScriptDirectory.from_config(Config(toml_file="pyproject.toml"))
    url = make_url(load_database_config().url.get_secret_value())
    with create_engine(url.set(drivername="postgresql+psycopg2")).connect() as connection:
        heads = MigrationContext.configure(connection).get_current_heads()
    if set(heads) == set(scripts.get_heads()):
        return "current"
    # Readiness can only follow a chain of explicitly compatible single-parent upgrades.
    if any(
        not isinstance(step.down_revision, str) or getattr(step.module, "compatible_with_parent", False) is not True
        for step in scripts.iterate_revisions("head", heads)
    ):
        return "maintenance"
    return "online"


if __name__ == "__main__":
    mode = migration_mode()
    # Existing hosts only understand the original two responses.
    print("online" if mode == "current" and "--include-current" not in sys.argv else mode)
