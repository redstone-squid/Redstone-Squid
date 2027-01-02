"""Give the designers in Flying Machine DB their own pages, with the accounts it lists for them.

Without `--execute` this only looks up their YouTube channels and lists what a person should check. With
it, each designer becomes a creator who has the credits that `scripts/import_fmdb.py` saved for them.
Designers without any account there are left out: two people can share a name, and some are AI models.

If someone here may already be a designer, by a handle that matches, the page waits as a suggestion for
staff. Credits that someone edited, or that already have an owner or a suggestion, are left alone, so a
stopped run can be repeated.

Needs a YouTube Data API key in `SQUID_YOUTUBE_API_KEY`.
"""

import argparse
import asyncio
import os
import sys
from collections import defaultdict
from collections.abc import Iterable, Mapping
from contextlib import AsyncExitStack
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

import httpx
from sqlalchemy import select

from scripts.import_fmdb import FmdbDesigner, FmdbMachine
from squid.bootstrap import Infrastructure
from squid.config import load_or_exit, load_worker_process_config
from squid.core.actors import ActingContext, UserActor
from squid.core.builds.domain.catalogues import ExternalCatalogue
from squid.core.builds.domain.models import BuildStatus
from squid.core.builds.models import Build, BuildCatalogueEntry, BuildCredit
from squid.core.creators.application.services import CreatorService
from squid.core.creators.domain.handles import Handle
from squid.core.creators.domain.names import fold_creator_name
from squid.core.creators.domain.platforms import Platform
from squid.core.creators.domain.suggestions import CreatorChange, SuggestionDecision, SuggestionStatus
from squid.core.creators.infrastructure.attribution import credit_creators
from squid.core.creators.infrastructure.youtube import YouTubeChannels
from squid.core.creators.models import CreatorSuggestion
from squid.core.errors import SquidError
from squid.core.pagination import FIRST_PAGE
from squid.core.persistence.engine import DatabaseEngine

SOURCE = "Listed as a designer on Flying Machine DB: https://flying-machine-db.vercel.app"


@dataclass(frozen=True, slots=True)
class Person:
    """A designer with the handles to publish."""

    designer: FmdbDesigner
    handles: tuple[Handle, ...]
    doubt: str | None
    """Why the YouTube handle may be wrong or was left out."""

    @property
    def name(self) -> str:
        return self.designer.to_credit().name

    @classmethod
    async def read(cls, designer: FmdbDesigner, youtube: YouTubeChannels, omitted: Iterable[str]) -> Person:
        handles: list[Handle] = []
        doubt = None
        if designer.mc_uuid:
            player = str(UUID(designer.mc_uuid))
            handles.append(Handle(Platform.JAVA, designer.mc_name or player, player))
        if (username := designer.youtube_username) and username not in omitted:
            found = await youtube.find(Handle(Platform.YOUTUBE, f"@{username}"))
            if found is None:
                doubt = f"no channel is at @{username} now, so it is left out"
            else:
                handles.append(found.handle)
                if fold_creator_name(found.title) != fold_creator_name(designer.youtube_name or ""):
                    doubt = f"@{username} is named {found.title!r} now, and {designer.youtube_name!r} in FMDB"
        if designer.dc_username:
            handles.append(Handle(Platform.DISCORD, designer.dc_username, designer.dc_user_id))
        return cls(designer, tuple(handles), doubt)


async def read_people(machines: Iterable[FmdbMachine], key: str, omitted: Iterable[str]) -> list[Person]:
    designers = {designer.id: designer for machine in machines for designer in machine.designers}
    async with httpx.AsyncClient(timeout=20) as http:
        youtube = YouTubeChannels(key, http)
        people = [await Person.read(designer, youtube, omitted) for designer in designers.values()]
    return [person for person in people if person.handles]


async def open_credits(database: DatabaseEngine, machines: Iterable[FmdbMachine]) -> Mapping[int, list[UUID]]:
    """Each designer's published credits that are still as imported and that nobody has or asks for."""
    designers = {
        (str(machine.id), designer.to_credit()): designer.id for machine in machines for designer in machine.designers
    }
    found: defaultdict[int, list[UUID]] = defaultdict(list)
    async with database.async_session() as session:
        pending = await session.scalars(
            select(CreatorSuggestion.selected_credits).where(CreatorSuggestion.status == SuggestionStatus.PENDING)
        )
        asked = {key for selected in pending for key in selected}
        owners = credit_creators()
        rows = await session.execute(
            select(BuildCredit, BuildCatalogueEntry.entry_id)
            .join(Build, Build.id == BuildCredit.build_id)
            .join(BuildCatalogueEntry, BuildCatalogueEntry.build_id == Build.id)
            .outerjoin(
                owners, (owners.c.build_id == BuildCredit.build_id) & (owners.c.position == BuildCredit.position)
            )
            .where(
                BuildCatalogueEntry.catalogue == ExternalCatalogue.FMDB,
                Build.submission_status == BuildStatus.APPROVED,
                BuildCredit.proposed_creator_id.is_(None),
                owners.c.creator_id.is_(None),
            )
        )
        for credit, entry_id in rows:
            designer = designers.get((entry_id, credit.to_credit()))
            if designer is not None and str(credit.id) not in asked:
                found[designer].append(credit.id)
    return found


async def add(creators: CreatorService, person: Person, credits: list[UUID]) -> str:
    """Give a designer these credits, adding their page if they have none, and say what happened."""
    decision = SuggestionDecision(dict.fromkeys(range(len(person.handles)), "public"), credits)
    for handle in person.handles:
        # An earlier run may have added them, and FMDB has new machines since.
        if handle.stable_id is not None and (known := await creators.with_id(handle.platform, handle.stable_id)):
            await creators.suggest(
                known, CreatorChange(credit_ids=tuple(credits)), decision=SuggestionDecision(credit_ids=credits)
            )
            return f"gave {len(credits)} credits to the existing page {known}"
    filed = await creators.suggest(None, CreatorChange(person.name, person.handles, (), tuple(credits), source=SOURCE))
    suggestion = filed.suggestion.id
    (review,) = (await creators.queue(selector=FIRST_PAGE, page_size=1, suggestion_id=suggestion)).items
    if any(handle.matches for handle in review.handles):
        return f"may be here already, so suggestion {suggestion} waits for staff"
    await creators.approve(suggestion, decision)
    return f"added with {len(person.handles)} handles and {len(credits)} credits"


async def run(people: list[Person], machines: list[FmdbMachine], *, staff: int) -> int:
    """Add everyone who still has open credits, and return how many failed."""
    config = load_or_exit(load_worker_process_config).runtime
    database = DatabaseEngine(config.database, application_name="squid-fmdb-creators")
    failures = 0
    async with AsyncExitStack() as resources:
        resources.push_async_callback(database.close)
        # Whoever can run this on the host may do anything, and the history names this account.
        actor = UserActor(account_id=staff, is_bot_owner=True)
        creators = Infrastructure(database, config, resources).open(ActingContext.direct(actor)).creators
        credits = await open_credits(database, machines)
        for person in people:
            if not (own := credits.get(person.designer.id)):
                continue
            try:
                outcome = await add(creators, person, own)
            except SquidError as error:
                failures += 1
                outcome = f"FAILED: {error}"
            print(f"{person.name}: {outcome}", flush=True)
    return failures


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("database", type=Path, help="FMDB's data/fmdb.sqlite3")
    parser.add_argument(
        "--omit", action="append", default=[], metavar="HANDLE", help="leave out a wrong YouTube handle"
    )
    parser.add_argument("--execute", action="store_true", help="add the pages instead of listing what to check")
    parser.add_argument("--staff", type=int, help="ID of the account that the pages' history names")
    arguments = parser.parse_args()
    if not (api_key := os.environ.get("SQUID_YOUTUBE_API_KEY")):
        parser.error("set SQUID_YOUTUBE_API_KEY")
    if arguments.execute and arguments.staff is None:
        parser.error("--execute needs --staff")
    catalogue = FmdbMachine.read_all(arguments.database)
    everyone = asyncio.run(read_people(catalogue, api_key, {handle.removeprefix("@") for handle in arguments.omit}))
    if arguments.execute:
        sys.exit(1 if asyncio.run(run(everyone, catalogue, staff=arguments.staff)) else 0)
    for person in everyone:
        print(f"{person.name}: " + ", ".join(f"{handle.platform} {handle.value}" for handle in person.handles))
    print("\nTo check:")
    for person in everyone:
        if person.doubt is not None:
            print(f"- {person.name}: {person.doubt}")
