"""Serve a sample catalogue on loopback with a disposable Docker database."""

import argparse
import base64
import logging
import os
import secrets
import shutil
import signal
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from tempfile import TemporaryDirectory

import anyio
import uvicorn
from alembic import command
from alembic.config import Config
from sqlalchemy import select

import squid.config
from squid import PROJECT_ROOT
from squid.api.app import create_api_app
from squid.config import ApiProcessConfig, DatabaseConfig
from squid.core.accounts.models import Account
from squid.core.builds.domain import BuildStatus
from squid.core.builds.history import BuildEditContext
from squid.core.builds.infrastructure.edit_scope import build_edit_scope
from squid.core.builds.models import BuildCredit, Door
from squid.core.persistence.engine import DatabaseEngine
from squid.core.search.infrastructure.projection import SearchProjectionWorker
from squid.core.tags.infrastructure.official import sync_official_tags
from squid.core.tags.models import TagAssignment, TagDefinition
from squid.core.tags.official import OFFICIAL_TAGS
from squid.logging_config import configure_api_logging

POSTGRES_IMAGE = "pgvector/pgvector:pg18@sha256:38681dc6eaf55308e2a4c6de392d131652dcfac70e1263e35cd9b5ea3fe39782"


@contextmanager
def temporary_postgres() -> Iterator[str]:
    """Keep Postgres on a Docker-assigned loopback port until the API exits."""
    name = f"squid-dev-{secrets.token_hex(8)}"
    password = secrets.token_hex(24)
    try:
        subprocess.run(
            [
                "docker",
                "run",
                "--detach",
                "--rm",
                "--name",
                name,
                "--publish",
                "127.0.0.1::5432",
                "--env",
                f"POSTGRES_PASSWORD={password}",
                POSTGRES_IMAGE,
            ],
            stdout=subprocess.DEVNULL,
            check=True,
        )
        address = subprocess.check_output(["docker", "port", name, "5432/tcp"], text=True).strip()
        # The image's initialization server accepts socket connections before TCP is ready.
        for _ in range(60):
            probe = subprocess.run(
                ["docker", "exec", name, "pg_isready", "-q", "-h", "127.0.0.1", "-U", "postgres"],
                check=False,
            )
            if probe.returncode == 0:
                yield f"postgresql://postgres:{password}@{address}/postgres"
                return
            if probe.returncode > 2:
                probe.check_returncode()
            time.sleep(1)
        msg = "PostgreSQL was not ready after one minute."
        raise SystemExit(msg)
    finally:
        subprocess.run(["docker", "rm", "--force", "--volumes", name], check=False, stdout=subprocess.DEVNULL)


async def seed_catalogue(config: DatabaseConfig) -> None:
    database = DatabaseEngine(config)
    try:
        async with database.async_session.begin() as session:
            await sync_official_tags(session, OFFICIAL_TAGS)
            submitter = Account()
            session.add(submitter)
            await session.flush()
            tags = {tag.stable_key: tag for tag in await session.scalars(select(TagDefinition))}
            edit = BuildEditContext.from_actor("dev_api", source="fixture", operation="create")
            async with build_edit_scope(session, edit):
                for name, creator, size, restriction in (
                    ("Copper Bolt", "CircuitSage", 5, "flush"),
                    ("Observerless Iris", "SkyBuilder", 3, "no_observers"),
                ):
                    session.add(
                        Door(
                            submission_status=BuildStatus.APPROVED,
                            submitter_account_id=submitter.id,
                            display_name=name,
                            build_credits=[BuildCredit(position=0, name=creator)],
                            door_width=size,
                            door_height=size,
                            door_depth=1,
                            orientation="Door",
                            width=size + 6,
                            height=size + 5,
                            depth=4,
                            tags=[TagAssignment(tags["regular"]), TagAssignment(tags[restriction])],
                        )
                    )

        # There is no background worker in this mode. Make the samples searchable now.
        async with database.async_session.begin() as session:
            worker = SearchProjectionWorker(session)
            while True:
                succeeded, failed = await worker.process_batch()
                if failed:
                    msg = "Could not index the sample catalogue."
                    raise SystemExit(msg)
                if not succeeded:
                    break
    finally:
        await database.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    if not shutil.which("docker"):
        parser.error("The local API needs Docker to run PostgreSQL.")

    signal.signal(signal.SIGTERM, signal.default_int_handler)
    print("Starting disposable PostgreSQL…", flush=True)
    with temporary_postgres() as url, TemporaryDirectory() as objects:
        # Alembic loads settings independently of the API. Isolate both from the checkout.
        squid.config.DEFAULT_DOTENV_PATH = Path(os.devnull)
        for key in list(os.environ):
            if key.upper().startswith("SQUID_"):
                del os.environ[key]
        os.environ["SQUID_DATABASE_URL"] = url
        config = ApiProcessConfig.from_values(
            {
                "database": {"url": url, "listener_url": url},
                "storage": {"local_directory": objects},
                "development_mode": True,
                "verification": {"code_pepper": secrets.token_hex()},
                "api": {
                    "port": args.port,
                    "secret": secrets.token_hex(),
                    "key_pepper": secrets.token_hex(),
                    "session_pepper": secrets.token_hex(),
                    "idempotency_active_key_id": "dev",
                    "idempotency_keys": {"dev": base64.b64encode(secrets.token_bytes(32)).decode()},
                    "cors_origins": (
                        "http://127.0.0.1:4321",
                        "http://localhost:4321",
                        f"http://127.0.0.1:{int(os.getenv('DEV_WEB_PORT', '4322'))}",
                    ),
                },
            }
        )
        print("Applying migrations and indexing sample doors…", flush=True)
        logging.getLogger("alembic.runtime.migration").setLevel(logging.WARNING)
        command.upgrade(Config(toml_file=PROJECT_ROOT / "pyproject.toml"), "head")
        anyio.run(seed_catalogue, config.database)
        configure_api_logging(config.logging, dev_mode=True)
        print(f"Browse http://127.0.0.1:{args.port}/v1/builds · Ctrl-C discards the database.", flush=True)
        uvicorn.run(
            create_api_app(config=config), host="127.0.0.1", port=args.port, proxy_headers=False, log_config=None
        )


if __name__ == "__main__":
    with suppress(KeyboardInterrupt):
        try:
            main()
        except subprocess.CalledProcessError as error:
            msg = "Failed to start PostgreSQL. Check that Docker is running locally."
            raise SystemExit(msg) from error
