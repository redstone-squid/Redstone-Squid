"""Schematic storage and preview publication against PostgreSQL.

Exercise content-addressed files, one primary attachment per build, version-scoped
fingerprint lookups, and coordination between preview publication and storage cleanup.
"""

import hashlib
from dataclasses import replace
from functools import partial
from pathlib import Path

import anyio
import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from whenever import Instant

import squid.core.persistence.model_registry  # noqa: F401
from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.actors import ActingContext, WorkerActor
from squid.core.artifacts.infrastructure import LocalArtifactStore
from squid.core.pagination import FIRST_PAGE
from squid.core.schematics.application import SchematicPublication
from squid.core.schematics.application.duplicates import DuplicateScope
from squid.core.schematics.application.jobs import SchematicJobService, VideoListFilters
from squid.core.schematics.application.preview_storage import SchematicPreviewStorage
from squid.core.schematics.application.storage import SchematicStorageService
from squid.core.schematics.domain.doors.detection import DoorCycle
from squid.core.schematics.domain.flight import (
    EngineFlight,
    FlightDetection,
    FlightStart,
    Launch,
    LaunchStep,
    MovementMode,
)
from squid.core.schematics.domain.layout import ComponentLayout
from squid.core.schematics.domain.models import (
    ANALYSIS_SCHEMA_VERSION,
    FingerprintPreset,
    SchematicFormat,
    SchematicLicense,
    SchematicVisibility,
)
from squid.core.schematics.domain.simulation import ControlUse
from squid.core.schematics.models import SchematicFile, SchematicJob
from tests.support.build_edits import build_edit_session
from tests.support.database import TEST_WORKER
from tests.unit.schematics.fakes import make_analysis

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def async_session_factory(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> async_sessionmaker[AsyncSession]:
    return migrated_session_factory


@pytest.fixture
async def schematic_tables(async_session_factory: async_sessionmaker[AsyncSession]) -> AsyncEngine:
    async with build_edit_session(async_session_factory) as session:
        account = Account()
        session.add(account)
        await session.flush()
        await session.execute(
            text("""
            INSERT INTO builds (id, submitter_account_id, category, submission_status, ai_generated)
            VALUES (1, :account, 'other', 0, false), (2, :account, 'other', 0, false)
        """),
            {"account": account.id},
        )
        await session.execute(text("INSERT INTO other_builds (build_id) VALUES (1), (2)"))
    return async_session_factory.kw["bind"]


@pytest.fixture
def preview_publisher(
    schematic_tables: AsyncEngine,
    async_session_factory: async_sessionmaker[AsyncSession],
    preview_artifacts: LocalArtifactStore,
) -> SchematicPreviewStorage:
    return SchematicPreviewStorage(
        preview_artifacts, uow_factory=partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)
    )


@pytest.fixture
def preview_artifacts(schematic_tables: AsyncEngine, tmp_path: Path) -> LocalArtifactStore:
    del schematic_tables
    return LocalArtifactStore(tmp_path / "objects")


@pytest.fixture
def repository(
    schematic_tables: AsyncEngine,
    async_session_factory: async_sessionmaker[AsyncSession],
    preview_artifacts: LocalArtifactStore,
    preview_publisher: SchematicPreviewStorage,
) -> partial[SchematicStorageService]:
    return partial(
        SchematicStorageService,
        preview_artifacts,
        uow_factory=partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER),
    )


async def _ready_preview_object(
    publisher: SchematicPreviewStorage,
    artifacts: LocalArtifactStore,
    object_key: str,
    *,
    byte_size: int = 42,
) -> None:
    content = b"p" * byte_size
    reservation = await publisher.reserve_preview_object(
        object_key,
        byte_size=byte_size,
        sha256=hashlib.sha256(content).hexdigest(),
    )
    if reservation.upload_required:
        await artifacts.put(object_key, content, content_type="image/png")
        await publisher.mark_preview_object_ready(reservation)


async def test_storing_the_same_bytes_twice_yields_one_row_and_one_digest(
    repository: partial[SchematicStorageService],
) -> None:
    """Repeated uploads of identical bytes must reuse their content-addressed file."""
    first = await repository(actor=TEST_WORKER.effective).put_file(
        b"schematic-bytes", source_format=SchematicFormat.LITEMATIC
    )
    second = await repository(actor=TEST_WORKER.effective).put_file(
        b"schematic-bytes", source_format=SchematicFormat.LITEMATIC
    )

    assert first == second
    assert await repository(actor=TEST_WORKER.effective).get_file(first) == b"schematic-bytes"


async def test_a_new_analysis_replaces_outdated_ones_and_redraws_only_changed_builds(
    repository: partial[SchematicStorageService], async_session_factory: async_sessionmaker[AsyncSession]
) -> None:
    store = repository(actor=TEST_WORKER.effective)
    sha256 = await store.put_file(b"s" * 256, source_format=SchematicFormat.LITEMATIC)
    current = replace(
        make_analysis(sha256=sha256, analyzer_version="nucleation-2.0", block_counts={"minecraft:repeater": 42}),
        analysis_schema_version=ANALYSIS_SCHEMA_VERSION,
    )
    misread = make_analysis(sha256=sha256, analyzer_version="nucleation-1.0", block_counts={"minecraft:stone": 42})
    await store.record_analysis(1, sha256, misread, primary=True, original_filename="first.litematic")
    await store.record_analysis(2, sha256, replace(current, analyzer_version="nucleation-1.0"), primary=True)
    async with async_session_factory.begin() as session:
        await session.execute(text("DELETE FROM schematic_render_queue"))
    before = [await store.get_featured(build_id) for build_id in (1, 2)]

    assert [set(file.build_ids) for file in await store.outdated_files("nucleation-2.0", limit=5)] == [{1, 2}]
    # After a rollback, the newer analysis stays.
    assert await store.outdated_files("nucleation-0.9", limit=5) == ()
    await store.record_failed_analysis(sha256, "nucleation-2.0")
    assert await store.outdated_files("nucleation-2.0", limit=5) == ()
    assert await store.outdated_files("nucleation-3.0", limit=5) != ()
    layout = ComponentLayout({"repeater[delay=1,facing=east]": ((0, 0, 0),)})
    assert await store.replace_analysis(replace(current, layout=layout), ()) == 2

    assert [await store.get_featured(build_id) for build_id in (1, 2)] == [
        replace(stored, analysis=current) for stored in before if stored is not None
    ]
    async with async_session_factory() as session:
        assert (await session.scalars(text("SELECT build_id FROM schematic_render_queue"))).all() == [1]
        components = select(SchematicFile.layout, SchematicFile.oldest_release, SchematicFile.oldest_release_component)
        assert (await session.execute(components)).one() == (
            {"repeater[delay=1,facing=east]": [[0, 0, 0]]},
            "Beta 1.3",
            "repeater",
        )
    assert await store.outdated_files("nucleation-2.0", limit=5) == ()
    assert await store.replace_analysis(current, ()) == 0


async def test_promoting_a_new_primary_demotes_the_previous_one(repository: partial[SchematicStorageService]) -> None:
    """Demote the old primary before promoting its replacement to satisfy the partial unique index."""
    first = await repository(actor=TEST_WORKER.effective).put_file(b"first", source_format=SchematicFormat.LITEMATIC)
    second = await repository(actor=TEST_WORKER.effective).put_file(b"second", source_format=SchematicFormat.LITEMATIC)
    await repository(actor=WorkerActor(worker_name="test")).record_analysis(
        1, first, make_analysis(), primary=True, original_filename="first.litematic"
    )

    await repository(actor=WorkerActor(worker_name="test")).record_analysis(
        1, second, make_analysis(), primary=True, original_filename="second.litematic"
    )

    primary = await repository(actor=TEST_WORKER.effective).get_featured(1)
    assert primary is not None
    assert primary.original_filename == "second.litematic"
    assert sum(stored.is_primary for stored in await repository(actor=TEST_WORKER.effective).list_for_build(1)) == 1


async def test_primary_replacement_wins_a_concurrent_render_publication(
    repository: partial[SchematicStorageService],
    preview_publisher: SchematicPreviewStorage,
    preview_artifacts: LocalArtifactStore,
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    first_digest = await repository(actor=TEST_WORKER.effective).put_file(
        b"first", source_format=SchematicFormat.LITEMATIC
    )
    second_digest = await repository(actor=TEST_WORKER.effective).put_file(
        b"second", source_format=SchematicFormat.LITEMATIC
    )
    first_id = await repository(actor=WorkerActor(worker_name="test")).record_analysis(
        1, first_digest, make_analysis(), primary=True
    )
    await repository(actor=WorkerActor(worker_name="test")).record_analysis(
        1, second_digest, make_analysis(), primary=False
    )
    await _ready_preview_object(preview_publisher, preview_artifacts, "renders/late.png")

    results: list[object | None] = []
    start = anyio.Event()

    async def publish_late_render() -> None:
        await start.wait()
        results.append(
            await preview_publisher.publish_fresh_preview(
                first_id,
                "late-recipe",
                "https://api.example/v1/schematic-renders/late/content",
                "renders/late.png",
                width=768,
                height=768,
                byte_size=42,
            )
        )

    async def replace_primary() -> None:
        await start.wait()
        await repository(actor=WorkerActor(worker_name="test")).record_analysis(
            1, second_digest, make_analysis(), primary=True
        )

    with anyio.fail_after(5):
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(publish_late_render)
            tasks.start_soon(replace_primary)
            start.set()

    assert len(results) == 1
    featured = await repository(actor=TEST_WORKER.effective).get_featured(1)
    assert featured is not None
    assert featured.file_sha256 == second_digest
    async with async_session_factory() as session:
        generated_links = set(
            await session.scalars(
                text(
                    "SELECT url FROM build_links "
                    "WHERE build_id = 1 AND media_type = 'render' "
                    "AND url = 'https://api.example/v1/schematic-renders/late/content'"
                )
            )
        )
        queued = await session.scalar(text("SELECT count(*) FROM schematic_render_queue WHERE build_id = 1"))
    assert generated_links == set()
    assert queued == 1


async def test_preview_cleanup_retains_an_object_referenced_by_multiple_builds(
    repository: partial[SchematicStorageService],
    preview_publisher: SchematicPreviewStorage,
    preview_artifacts: LocalArtifactStore,
) -> None:
    digest = await repository(actor=TEST_WORKER.effective).put_file(
        b"shared-preview", source_format=SchematicFormat.LITEMATIC
    )
    first_id = await repository(actor=WorkerActor(worker_name="test")).record_analysis(
        1, digest, make_analysis(), primary=True
    )
    second_id = await repository(actor=WorkerActor(worker_name="test")).record_analysis(
        2, digest, make_analysis(), primary=True
    )
    shared_key = "renders/shared.png"
    orphan_key = "renders/orphan.png"
    await _ready_preview_object(preview_publisher, preview_artifacts, shared_key)
    await _ready_preview_object(preview_publisher, preview_artifacts, orphan_key)
    for schematic_id, build_id in ((first_id, 1), (second_id, 2)):
        rendered = await preview_publisher.publish_fresh_preview(
            schematic_id,
            "shared-recipe",
            f"https://api.example/builds/{build_id}/shared-preview",
            shared_key,
            width=768,
            height=768,
            byte_size=42,
        )
        assert rendered is not None

    removed = await preview_publisher.cleanup_unreferenced_preview_objects(
        older_than=Instant.now().add(hours=1),
        limit=10,
    )

    assert removed == 1
    assert await preview_artifacts.stat(orphan_key) is None
    assert await preview_artifacts.stat(shared_key) is not None


async def test_a_fingerprint_lookup_finds_the_same_build_resubmitted_under_another_id(
    repository: partial[SchematicStorageService],
) -> None:
    shared = make_analysis(shape="translated-shape")
    for build_id, payload in ((1, b"original"), (2, b"moved")):
        digest = await repository(actor=TEST_WORKER.effective).put_file(
            payload, source_format=SchematicFormat.LITEMATIC
        )
        await repository(actor=WorkerActor(worker_name="test")).record_analysis(build_id, digest, shared, primary=True)

    matches = await repository(actor=TEST_WORKER.effective).find_fingerprint_matches(
        "translated-shape",
        preset=FingerprintPreset.SHAPE,
        analyzer_version=shared.analyzer_version,
        scope=DuplicateScope(2),
    )

    assert [match.build_id for match in matches] == [1]


async def test_publication_round_trips_and_reanalysis_does_not_reset_it(
    repository: partial[SchematicStorageService],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    now = Instant.parse_iso("2026-08-11T12:00:00Z")
    async with build_edit_session(async_session_factory) as session:
        account = Account()
        session.add(account)
        await session.flush()
        account_id = account.id
    digest = await repository(actor=TEST_WORKER.effective).put_file(
        b"public", source_format=SchematicFormat.SPONGE_SCHEM
    )
    publication = SchematicPublication(
        visibility=SchematicVisibility.PUBLIC_DOWNLOAD,
        license=SchematicLicense.CC_BY_4_0,
        rights_attested_at=now,
        rights_attested_by_account_id=account_id,
        published_at=now,
    )
    schematic_id = await repository(actor=WorkerActor(worker_name="test")).record_analysis(
        1, digest, make_analysis(), primary=True, publication=publication
    )

    await repository(actor=WorkerActor(worker_name="test")).record_analysis(
        1, digest, make_analysis(block_count=59), primary=True
    )
    stored = await repository(actor=TEST_WORKER.effective).get_for_build(1, schematic_id)

    assert stored is not None
    assert stored.publication == publication
    assert stored.analysis.metrics.block_count == 59


async def test_simulation_results_and_launches_survive_an_analysis_that_cannot_measure_them(
    repository: partial[SchematicStorageService],
) -> None:
    worker = repository(actor=WorkerActor(worker_name="test"))
    digest = await worker.put_file(b"door", source_format=SchematicFormat.LITEMATIC)
    schematic_id = await worker.record_analysis(1, digest, make_analysis(), primary=True)
    cycle = DoorCycle((ControlUse(0, (7, 3, 0)), ControlUse(9, (7, 3, 0))), opening_time=6, closing_time=7)

    launch = Launch((LaunchStep("update", 0, (1, 0, 2)), LaunchStep("power", 4, (0, 0, 0), 2)))
    flights = (
        EngineFlight("Java 1.12.2 (Xcom C++)", "", ()),
        EngineFlight("Java 26.3 (dryhb C)", "3506", (MovementMode((0, 0, -1), 10, 12, 18),), (launch,)),
    )
    flight = FlightDetection(modes=flights[1].modes, engines=flights)

    await worker.record_door_cycle(schematic_id, cycle, engine_version="nucleation-test")
    await worker.record_analysis(1, digest, replace(make_analysis(), flight=flight), primary=True, launches=(launch,))
    # Without the launches, the engines cannot start it.
    await worker.record_analysis(1, digest, replace(make_analysis(), flight=FlightDetection()), primary=True)

    stored = await worker.get_featured(1)
    assert stored is not None
    assert stored.door_cycle == cycle
    assert stored.flights == flights
    assert stored.launches == (launch,)
    assert stored.starts(flight.modes) == (FlightStart(launch, (0, 0, -1)),)
    # Another build of the file has no launches, so neither result may replace the other.
    await worker.record_analysis(2, digest, make_analysis(), primary=True)
    outdated = await worker.outdated_files("nucleation-1.0", limit=5)
    assert [(file.build_ids, file.launches) for file in outdated] == [((1,), (launch,)), ((2,), ())]
    later = make_analysis(sha256=digest, analyzer_version="nucleation-1.0")
    assert await worker.replace_analysis(replace(later, flight=FlightDetection()), ()) == 1
    kept = await worker.get_featured(1)
    assert kept is not None
    assert kept.flights == flights


async def test_video_listing_keeps_the_callers_jobs_for_files_their_attachment_still_holds(
    repository: partial[SchematicStorageService],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    context = ActingContext.worker("test")
    door = await repository(actor=TEST_WORKER.effective).put_file(b"door", source_format=SchematicFormat.LITEMATIC)
    door_id = await repository(actor=context.effective).record_analysis(1, door, make_analysis(), primary=True)
    lamp = await repository(actor=TEST_WORKER.effective).put_file(b"lamp", source_format=SchematicFormat.LITEMATIC)
    lamp_id = await repository(actor=context.effective).record_analysis(2, lamp, make_analysis(), primary=True)
    jobs = SchematicJobService(
        uow_factory=partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER), actor=context.effective
    )

    async def submit(account_id: int, schematic_id: int, sha256: str) -> int:
        # Insert directly: submission admits only two unfinished videos per account.
        video = {"account_id": account_id, "build_id": 1, "schematic_id": schematic_id, "source_sha256": sha256}
        async with async_session_factory.begin() as session:
            job = SchematicJob(operation="render_video", params={"video": video})
            session.add(job)
            await session.flush()
            return job.id

    older = await submit(10, door_id, door)
    await submit(11, door_id, door)
    await submit(10, door_id, "f" * 64)
    newer = await submit(10, lamp_id, lamp)

    listed = await jobs.list_videos(10, filters=VideoListFilters(), selector=FIRST_PAGE, page_size=1)
    assert ([job.id for job in listed.items], listed.total) == ([newer], 2)
    assert listed.next is not None
    rest = await jobs.list_videos(10, filters=VideoListFilters(), selector=listed.next.selector(), page_size=1)
    assert [job.id for job in rest.items] == [older]
    one = await jobs.list_videos(10, filters=VideoListFilters((door_id,)), selector=FIRST_PAGE, page_size=20)
    assert [job.id for job in one.items] == [older]
    both = await jobs.list_videos(10, filters=VideoListFilters((door_id, lamp_id)), selector=FIRST_PAGE, page_size=20)
    assert ([job.id for job in both.items], both.total) == ([newer, older], 2)
