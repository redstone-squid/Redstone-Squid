"""Import the flying machines of Flying Machine DB as approved builds.

https://github.com/KK-mp4/fmdb

Without `--execute` this only reads FMDB's database and reports what needs a person: machines whose
Minecraft versions are unclear, likely duplicates, and sources that are not videos. With it, each machine is saved with its
schematic in one transaction. Machines already imported are skipped, so a stopped run can be repeated.
They only get FMDB's start steps, if nobody has written any here.

FMDB's own measurements are used. The machines are not flown again.
"""

import argparse
import asyncio
import hashlib
import json
import re
import sqlite3
import sys
from collections import defaultdict
from collections.abc import Iterable, Iterator
from contextlib import AsyncExitStack, closing
from dataclasses import dataclass, replace
from itertools import groupby, permutations, product
from pathlib import Path
from typing import Self
from urllib.parse import urlsplit

import nucleation
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from whenever import Instant

from squid.bootstrap import Infrastructure
from squid.config import load_or_exit, load_worker_process_config
from squid.core.accounts.models import Account
from squid.core.builds.domain import BuildSpec, Credit, FlyingMachineSpec, MediaLink
from squid.core.builds.domain.catalogues import ExternalCatalogue
from squid.core.builds.domain.completion import CompletionDate
from squid.core.builds.domain.credits import CreditedName, Creditee, CreditKind, NoOne, ProviderIdentity
from squid.core.builds.domain.models import BuildKind, BuildStatus
from squid.core.builds.domain.version_spec import EditionSpec, VersionRange, VersionSpec
from squid.core.builds.history import BuildEditContext
from squid.core.builds.infrastructure.edit_scope import build_edit_scope
from squid.core.builds.models import Build, BuildCatalogueEntry
from squid.core.persistence.engine import DatabaseEngine
from squid.core.schematics.application.attachments import SchematicPublication
from squid.core.schematics.application.storage import SchematicStorageService
from squid.core.schematics.domain.flight import EngineFlight, Flight, FlightDetection, Launch, MovementMode
from squid.core.schematics.domain.formats import inflated_size_at_most, sniff_schematic_format
from squid.core.schematics.domain.models import SchematicLicense, SchematicLimits, SchematicVisibility
from squid.core.schematics.domain.values import Vector3
from squid.core.schematics.infrastructure.fmdb import FmdbStep
from squid.core.schematics.infrastructure.mapping import launches_to_json
from squid.core.schematics.infrastructure.worker import SchematicWorkerPool
from squid.core.schematics.models import BuildSchematic
from squid.core.settings.models import ServerSetting
from squid.core.tags.models import OfficialTagSync
from squid.core.tags.official import OFFICIAL_TAGS
from squid.core.worker_context import worker_execution

WORKER = "fmdb_import"
FIRST_RELEASES = {
    "1.5+": "1.5.0",
    "1.8+": "1.8.0",
    "1.11+": "1.11.0",
    "1.12+": "1.12.0",
    "1.13+": "1.13.0",
    "1.15+": "1.15.0",
}
"""The first release with every block in the machine, which is all that FMDB's "assumed version" means."""
FMDB_HOST = "flying-machine-db.vercel.app"
ENGINE_RELEASES = ("1.8.9", "1.12.2", "1.15.2", "26.3.0")
"""The releases that FMDB's engines imitate."""

QUERY = """
    SELECT id, original_filename, original_sha256, original_file, ir, creation_date, source_url,
        assumed_mcje_version_support AS first_version, size_x, size_y, size_z,
        json(designers) AS designer_ids, json(movement_modes) AS modes, engine_results,
        json_extract(metadata_json, '$.description') AS description,
        json_extract(metadata_json, '$.starting_sequence') AS starting_sequence
    FROM flying_machines ORDER BY id
"""


class FmdbRecord(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


class FmdbMode(FmdbRecord):
    x: int
    y: int
    z: int
    cycle_gt: int
    """FMDB writes very long cycles as strings."""
    minimal_push_limit: int | None
    pinhole_size: int | None

    def to_mode(self) -> MovementMode:
        return MovementMode((self.x, self.y, self.z), self.cycle_gt, self.minimal_push_limit, self.pinhole_size)


class FmdbEngineRun(FmdbRecord):
    revision: str
    modes: tuple[FmdbMode, ...]
    errors: tuple[str, ...] = ()

    @property
    def skipped(self) -> bool:
        """Whether the engine never ran, because the machine is too new for it or needs blocks it lacks."""
        return any(error.startswith("Skipped:") for error in self.errors)


class FmdbDesigner(FmdbRecord):
    display_name: str | None
    youtube_name: str | None
    dc_name: str | None
    mc_name: str | None
    dc_username: str | None
    youtube_username: str | None
    mc_uuid: str | None

    def to_credit(self) -> Credit:
        """Credit the name FMDB shows. Only a Minecraft UUID can ever connect it to an account."""
        name = next(
            filter(
                None,
                (
                    self.display_name,
                    self.youtube_name,
                    self.dc_name,
                    self.mc_name,
                    self.youtube_username,
                    self.dc_username,
                ),
            )
        )
        who: Creditee = CreditedName(name)
        if self.mc_uuid:
            who = ProviderIdentity(
                kind=CreditKind.MINECRAFT_JAVA, name=name, username=self.mc_name, subject=self.mc_uuid
            )
        elif self.dc_username:
            who = ProviderIdentity(kind=CreditKind.DISCORD, name=name, username=self.dc_username)
        return Credit(who=who)


class FmdbMachine(FmdbRecord):
    id: int
    original_filename: str
    original_sha256: str
    original_file: bytes = Field(repr=False)
    ir: bytes = Field(repr=False)
    """The same blocks as a Nucleation snapshot."""
    creation_date: int | None
    source_url: str | None
    first_version: str
    size_x: int
    size_y: int
    size_z: int
    description: str | None
    designers: tuple[FmdbDesigner, ...]
    modes: tuple[FmdbMode, ...]
    engine_results: dict[str, FmdbEngineRun]
    starting_sequence: tuple[tuple[FmdbStep, ...], ...]
    """Empty if FMDB could start the machine by itself."""

    @classmethod
    def read_all(cls, path: Path) -> list[Self]:
        with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro&immutable=1", uri=True)) as database:
            database.row_factory = sqlite3.Row
            designers = {row["id"]: dict(row) for row in database.execute("SELECT * FROM designers")}
            return [
                cls.model_validate(
                    {
                        **dict(row),
                        "designers": [designers[key] for key in json.loads(row["designer_ids"])],
                        "modes": json.loads(row["modes"]),
                        "engine_results": json.loads(row["engine_results"] or "{}"),
                        "starting_sequence": json.loads(row["starting_sequence"] or "[]"),
                    }
                )
                for row in database.execute(QUERY)
            ]

    @property
    def launches(self) -> tuple[Launch, ...]:
        return tuple(Launch(tuple(step.to_domain() for step in steps)) for steps in self.starting_sequence)

    @property
    def video(self) -> MediaLink | None:
        link = MediaLink.guess(self.source_url) if self.source_url else None
        return link if link is not None and link.media_type == "video" else None

    @property
    def completion_evidence(self) -> str | None:
        """The message or post that dates the machine. FMDB's own pages are left out, as every build links to one."""
        if not self.source_url or self.video is not None or urlsplit(self.source_url).hostname == FMDB_HOST:
            return None
        return self.source_url

    def flight(self) -> FlightDetection | None:
        """What FMDB's engines saw, or None for the machines that were measured by hand."""
        if not self.engine_results:
            return None
        return FlightDetection(
            modes=tuple(mode.to_mode() for mode in self.modes),
            engines=tuple(
                EngineFlight(engine, run.revision, tuple(mode.to_mode() for mode in run.modes))
                for engine, run in self.engine_results.items()
                if not run.skipped
            ),
        )

    def to_build(self, versions: VersionSpec, *, submitter: int) -> Build:
        """Prepare an approved build. FMDB's name only describes the movements, as our own titles do."""
        created = Instant.from_timestamp(self.creation_date).to_stdlib() if self.creation_date is not None else None
        build = Build.from_spec(
            BuildSpec(
                category=BuildKind.FLYING_MACHINE,
                description=(self.description or "").strip() or None,
                dimensions=(self.size_x, self.size_y, self.size_z),
                version_spec=versions,
                credits=tuple(designer.to_credit() for designer in self.designers)
                or (Credit(who=NoOne(CreditKind.UNKNOWN)),),
                links=(self.video,) if self.video is not None else (),
                completion_time=str(CompletionDate(created.year, created.month, created.day)) if created else None,
                completion_evidence=self.completion_evidence,
                details=FlyingMachineSpec(modes=tuple(mode.to_mode() for mode in self.modes)),
            )
        )
        build.submitter_account_id = submitter
        build.submission_status = BuildStatus.APPROVED
        build.catalogue_entries.append(BuildCatalogueEntry(ExternalCatalogue.FMDB, str(self.id)))
        return build


FACINGS: dict[str | None, Vector3] = {
    "east": (1, 0, 0),
    "west": (-1, 0, 0),
    "up": (0, 1, 0),
    "down": (0, -1, 0),
    "south": (0, 0, 1),
    "north": (0, 0, -1),
}


@dataclass(frozen=True, slots=True)
class Layout:
    """A machine's blocks, for finding others that only differ in which pistons are sticky.

    FMDB lists such a machine again when it flies in fewer directions. Here the one with more directions
    already competes in every category of the other.
    """

    machine: FmdbMachine
    blocks: dict[Vector3, tuple[str, Vector3]]
    """Each block's name and facing, with sticky pistons named as plain ones."""
    push_only: bool

    @classmethod
    def of(cls, machine: FmdbMachine) -> Self:
        blocks: dict[Vector3, tuple[str, Vector3]] = {}
        push_only = True
        for block in json.loads(nucleation.Schematic.from_snapshot(machine.ir).get_non_air_blocks_json()):
            name = block["name"]
            if name == "minecraft:sticky_piston":
                name, push_only = "minecraft:piston", False
            facing = FACINGS.get(dict(block["properties"]).get("facing"), (0, 0, 0))
            blocks[block["x"], block["y"], block["z"]] = name, facing
        return cls(machine, blocks, push_only)

    def standing(self) -> tuple[tuple[Vector3, str, Vector3], ...]:
        """The blocks turned and mirrored into a fixed orientation, which equal layouts share."""
        return min(self._turned(*turn) for turn in product(((0, 2), (2, 0)), (1, -1), (1, -1)))

    def _turned(self, axes: tuple[int, int], x_sign: int, z_sign: int) -> tuple[tuple[Vector3, str, Vector3], ...]:
        def turn(vector: Vector3) -> Vector3:
            return x_sign * vector[axes[0]], vector[1], z_sign * vector[axes[1]]

        turned = [(turn(position), name, turn(facing)) for position, (name, facing) in self.blocks.items()]
        x, y, z = (min(position[axis] for position, _, _ in turned) for axis in range(3))
        return tuple(sorted(((a - x, b - y, c - z), name, facing) for (a, b, c), name, facing in turned))

    def replaces(self, other: Self) -> bool:
        """Whether this machine does as well in every category that `other`, of the same layout, enters."""
        paces, others = (Flight.paces(mode.to_mode() for mode in layout.machine.modes) for layout in (self, other))
        return self.push_only >= other.push_only and all(
            flight in paces and paces[flight] <= pace for flight, pace in others.items()
        )


def likely_duplicates(machines: Iterable[FmdbMachine]) -> Iterator[tuple[FmdbMachine, FmdbMachine]]:
    """Pair each machine that adds nothing with one that replaces it. Equals appear both ways round."""
    sizes: defaultdict[tuple[int, ...], list[FmdbMachine]] = defaultdict(list)
    for machine in machines:
        sizes[machine.size_y, *sorted((machine.size_x, machine.size_z))].append(machine)
    layouts: defaultdict[tuple[tuple[Vector3, str, Vector3], ...], list[Layout]] = defaultdict(list)
    for group in sizes.values():
        if len(group) > 1:
            for layout in map(Layout.of, group):
                layouts[layout.standing()].append(layout)
    for group in layouts.values():
        for extra, kept in permutations(group, 2):
            if kept.replaces(extra):
                yield extra.machine, kept.machine


@dataclass(frozen=True, slots=True)
class VersionReading:
    """The Java releases a machine works in, as far as FMDB's engines show."""

    spec: VersionSpec
    doubt: str | None
    """Why the releases are unclear, or None if an engine for every release confirmed the movements."""

    @classmethod
    def of(cls, machine: FmdbMachine) -> Self:
        """Trust the block-based first version only as far as engines repeat the published movements."""
        first = FIRST_RELEASES[machine.first_version]
        expected = _movements(machine.modes)
        results: dict[str, str] = {}
        for release in ENGINE_RELEASES:
            if _release_key(release) < _release_key(first):
                continue
            runs = [
                _movements(run.modes)
                for engine, run in machine.engine_results.items()
                if not run.skipped and _engine_release(engine) == release
            ]
            if not runs:
                results[release] = "not tested"
            elif expected in runs:
                results[release] = "works"
            else:
                results[release] = "moves differently" if any(runs) else "does not fly"
        tested = list(results)
        ranges: list[VersionRange] = []
        for works, group in groupby(tested, key=lambda release: results[release] == "works"):
            releases = list(group)
            if works:
                start = first if releases[0] == tested[0] else releases[0]
                end = None if releases[-1] == tested[-1] else releases[-1]
                ranges.append(VersionRange.model_validate({"from": start, "to": end}))
        spec = VersionSpec(java=EditionSpec(include=tuple(ranges)))
        if all(result == "works" for result in results.values()):
            return cls(spec, None)
        return cls(spec, ", ".join(f"{release} {result}" for release, result in results.items()))


def _release_key(release: str) -> tuple[int, ...]:
    return tuple(map(int, release.split(".")))


def _engine_release(engine: str) -> str:
    """The release in an engine's name, such as `Java 26.3 (dryhb C)`."""
    match = re.fullmatch(r"Java ([\d.]+) \(.+\)", engine)
    if match is None or (release := f"{match[1]}.0" if match[1].count(".") == 1 else match[1]) not in ENGINE_RELEASES:
        msg = f"Unknown FMDB engine: {engine}"
        raise ValueError(msg)
    return release


def _movements(modes: Iterable[FmdbMode]) -> set[tuple[int, int, int, int]]:
    return {(mode.x, mode.y, mode.z, mode.cycle_gt) for mode in modes}


def report(machines: list[FmdbMachine]) -> Iterator[str]:
    """List what a person should look at, as Markdown."""
    readings = {machine.id: VersionReading.of(machine) for machine in machines}
    unclear = {key: reading for key, reading in readings.items() if reading.doubt is not None}
    yield f"# {len(machines)} machines\n\n## Unclear Minecraft versions ({len(unclear)})\n"
    yield "| Machine | First version by blocks | Imported as | What the engines show |\n| --- | --- | --- | --- |"
    for machine in machines:
        if (reading := unclear.get(machine.id)) is not None:
            imported = str(reading.spec.java) or "Java, versions unknown"
            yield f"| FM-{machine.id} | {machine.first_version} | {imported} | {reading.doubt} |"
    duplicates = list(likely_duplicates(machines))
    yield f"\n## Likely duplicates ({len(duplicates)})\n"
    yield from (f"- FM-{extra.id} adds nothing to FM-{kept.id}" for extra, kept in duplicates)
    evidence = [machine for machine in machines if machine.completion_evidence]
    own_pages = [
        machine
        for machine in machines
        if machine.source_url and machine.video is None and not machine.completion_evidence
    ]
    for label, sources in (("Sources saved as completion evidence", evidence), ("Sources left out", own_pages)):
        yield f"\n## {label} ({len(sources)})\n"
        yield from (f"- FM-{machine.id}: {machine.source_url}" for machine in sources)
    for label, missing in (
        ("No designer", [machine.id for machine in machines if not machine.designers]),
        ("No date", [machine.id for machine in machines if machine.creation_date is None]),
        ("No source", [machine.id for machine in machines if not machine.source_url]),
    ):
        yield f"\n## {label} ({len(missing)})\n\n" + ", ".join(f"FM-{key}" for key in missing)


class FmdbImport:
    """Save machines one at a time, each in its own transaction."""

    def __init__(self, infra: Infrastructure, pool: SchematicWorkerPool, *, submitter: int, attestor: int) -> None:
        self._infra = infra
        self._pool = pool
        self._submitter = submitter
        self._attestor = attestor
        config = infra.config.schematics
        self._limits = SchematicLimits(
            max_upload_bytes=config.max_upload_bytes,
            max_inflated_bytes=config.max_inflated_bytes,
            max_allocated_volume=config.max_allocated_volume,
            max_axis_length=config.max_axis_length,
        )

    async def setup_problem(self) -> str | None:
        """Why this database or these accounts cannot be used, or None."""
        async with self._infra.db.async_session() as session:
            latest = select(OfficialTagSync.revision).order_by(OfficialTagSync.created_at.desc()).limit(1)
            if await session.scalar(latest) != OFFICIAL_TAGS.revision:
                return "The official tags of this release are not synced."
            for account_id in {self._submitter, self._attestor}:
                if await session.get(Account, account_id) is None:
                    return f"Account {account_id} does not exist."
        return None

    async def imported(self) -> set[str]:
        async with self._infra.db.async_session() as session:
            entries = select(BuildCatalogueEntry.entry_id).where(
                BuildCatalogueEntry.catalogue == ExternalCatalogue.FMDB
            )
            return set(await session.scalars(entries))

    async def announcement_problem(self) -> str | None:
        """Why saving would flood Discord, or None. The bot posts each approved build to every builds channel."""
        async with self._infra.db.async_session() as session:
            channels = await session.scalar(select(func.count(ServerSetting.builds_channel_id)))
        if channels:
            return f"{channels} servers have a builds channel, which would get a post for every machine."
        return None

    async def save(self, machine: FmdbMachine) -> int:
        """Save a machine with its schematic and return the build's ID."""
        data = machine.original_file
        if len(data) > self._limits.max_upload_bytes or hashlib.sha256(data).hexdigest() != machine.original_sha256:
            msg = "The file is too large or differs from its recorded digest."
            raise ValueError(msg)
        inflated_size_at_most(data, self._limits.max_inflated_bytes)
        source_format = sniff_schematic_format(data, filename_hint=machine.original_filename)
        if source_format is None:
            msg = "The file is not a schematic."
            raise ValueError(msg)
        analysis = await self._pool.analyze(data, limits=self._limits, with_lattice=True, source_format=source_format)
        analysis = replace(analysis, flight=machine.flight())
        build = machine.to_build(VersionReading.of(machine).spec, submitter=self._submitter)

        with worker_execution(WORKER) as context:
            services = self._infra.open(context)
            storage = SchematicStorageService(
                self._infra.artifacts, uow_factory=services.uow_factory, actor=context.effective
            )
            digest = await storage.put_file(data, source_format=source_format)
            now = Instant.now()
            async with (
                services.uow_factory() as uow,
                uow.builds.editing(
                    actor=WORKER,
                    source=WORKER,
                    operation="create",
                    correlation_kind="fmdb_entry",
                    correlation_id=str(machine.id),
                ),
            ):
                await uow.builds.save(build)
                if machine.creation_date is None:
                    # Saving assumes that an undated build was finished when it was submitted.
                    build.completion_at = None
                await uow.schematic_metadata.record_analysis(
                    build.id,
                    digest,
                    analysis,
                    primary=True,
                    original_filename=machine.original_filename,
                    uploaded_by_account_id=self._submitter,
                    publication=SchematicPublication(
                        visibility=SchematicVisibility.PUBLIC_DOWNLOAD,
                        license=SchematicLicense.ALL_RIGHTS_RESERVED,
                        rights_attested_at=now,
                        rights_attested_by_account_id=self._attestor,
                        published_at=now,
                    ),
                    launches=machine.launches,
                )
                await uow.commit()
        return build.id

    async def add_launches(self, machine: FmdbMachine) -> bool:
        """Give an imported machine its start steps, unless its file changed or already has some.

        FMDB used these steps for the results that were imported, so those stay.
        """
        async with self._infra.db.async_session() as session:
            attachment = await session.scalar(
                select(BuildSchematic)
                .join(BuildCatalogueEntry, BuildCatalogueEntry.build_id == BuildSchematic.build_id)
                .where(
                    BuildCatalogueEntry.catalogue == ExternalCatalogue.FMDB,
                    BuildCatalogueEntry.entry_id == str(machine.id),
                    BuildSchematic.file_sha256 == machine.original_sha256,
                    BuildSchematic.launches == [],
                )
            )
            if attachment is None:
                return False
            context = BuildEditContext.from_actor(
                WORKER, source=WORKER, correlation_kind="fmdb_entry", correlation_id=str(machine.id)
            )
            async with build_edit_scope(session, context):
                attachment.launches = launches_to_json(machine.launches)
                await session.flush()
            await session.commit()
        return True


async def run(machines: list[FmdbMachine], *, submitter: int, attestor: int, limit: int | None) -> int:
    """Import the machines that are missing and return how many failed, counting a refusal as one."""
    config = load_or_exit(load_worker_process_config).runtime
    database = DatabaseEngine(config.database, application_name="squid-fmdb-import")
    async with AsyncExitStack() as resources, SchematicWorkerPool(config.schematics).running() as pool:
        resources.push_async_callback(database.close)
        importer = FmdbImport(Infrastructure(database, config, resources), pool, submitter=submitter, attestor=attestor)
        if problem := await importer.setup_problem():
            print(problem, file=sys.stderr)
            return 1
        done = await importer.imported()
        waiting = [machine for machine in machines if str(machine.id) not in done][:limit]
        print(f"{len(done)} machines are already imported. Importing {len(waiting)}.", flush=True)
        failures = 0
        added = 0
        for machine in machines:
            if str(machine.id) in done and machine.launches:
                added += await importer.add_launches(machine)
        print(f"Added start steps to {added} machines that were imported before.", flush=True)
        for machine in waiting:
            if problem := await importer.announcement_problem():
                print(f"Stopped before FM-{machine.id}: {problem}", file=sys.stderr)
                return failures + 1
            try:
                build_id = await importer.save(machine)
            except Exception as error:
                # One unreadable machine should not hold back the rest. A rerun tries it again.
                failures += 1
                print(f"FM-{machine.id} FAILED: {error!r}", flush=True)
            else:
                print(f"FM-{machine.id} -> build #{build_id}", flush=True)
    print(f"Imported {len(waiting) - failures} machines. {failures} failed.")
    return failures


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("database", type=Path, help="FMDB's data/fmdb.sqlite3")
    parser.add_argument("--execute", action="store_true", help="save builds instead of printing the report")
    parser.add_argument("--submitter", type=int, help="ID of the account that submits the builds")
    parser.add_argument("--attestor", type=int, help="ID of the account that attests the right to publish the files")
    parser.add_argument("--limit", type=int, help="import at most this many machines")
    arguments = parser.parse_args()
    catalogue = FmdbMachine.read_all(arguments.database)
    if not arguments.execute:
        print("\n".join(report(catalogue)))
        sys.exit()
    if arguments.submitter is None or arguments.attestor is None:
        parser.error("--execute needs --submitter and --attestor")
    failed = asyncio.run(
        run(catalogue, submitter=arguments.submitter, attestor=arguments.attestor, limit=arguments.limit)
    )
    sys.exit(1 if failed else 0)
