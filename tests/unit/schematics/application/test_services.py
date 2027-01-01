"""Schematic application service tests."""

import gzip
import zlib
from collections.abc import Callable
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest
from whenever import Instant

from squid.core.actors import ActingContext, Actor, AnonymousActor, UserActor, WorkerActor
from squid.core.errors import DataIntegrityError
from squid.core.permissions.application import PermissionService
from squid.core.schematics.application import (
    CachedRender,
    ConvertRequest,
    FreshRender,
    IngestRequest,
    RenderRequest,
    RenderSkipReason,
    SchematicPreviewService,
    SchematicPublication,
    SchematicService,
    SkippedRender,
)
from squid.core.schematics.application.duplicates import DuplicateDetectionPolicy
from squid.core.schematics.domain.doors.detection import DoorCycle, DoorDetection
from squid.core.schematics.domain.models import (
    SchematicFormat,
    SchematicLicense,
    SchematicLimits,
    SchematicVisibility,
)
from squid.core.schematics.domain.simulation import ControlUse
from squid.core.schematics.domain.values import VerifiedResourcePack
from squid.core.schematics.errors import (
    DecompressionBudgetExceededError,
    InvalidSchematicError,
    SchematicNotFoundError,
    SchematicSupportUnavailableError,
    SchematicTooLargeError,
    SchematicWorkerCrashedError,
)
from tests.support.database import TEST_WORKER
from tests.support.permissions import permission_uow_factory
from tests.unit.api.fakes import EmptyPermissionStore
from tests.unit.schematics.fakes import (
    FakeSchematicAnalyzer,
    FakeSchematicStore,
    FakeVersionResolver,
    make_analysis,
)


def litematic_bytes(payload: bytes = b"") -> bytes:
    """Return a gzipped NBT prefix with litematic markers for sniffing.

    It is not a complete engine-readable schematic; the analyzer is stubbed in these tests.
    """
    body = (
        b"\x0a\x00\x00"
        + b"\x0a"
        + len(b"Metadata").to_bytes(2, "big")
        + b"Metadata"
        + b"\x0a"
        + len(b"Regions").to_bytes(2, "big")
        + b"Regions"
        + payload
    )
    return gzip.compress(body)


class FakeResourcePack:
    """Return deterministic operator-owned pack bytes without filesystem I/O."""

    def __init__(self, data: bytes = b"resource-pack", *, failure: Exception | None = None) -> None:
        self.data = data
        self.failure = failure
        self.load_calls = 0

    async def load(self) -> VerifiedResourcePack:
        self.load_calls += 1
        if self.failure is not None:
            raise self.failure
        return VerifiedResourcePack.from_bytes(self.data)

    async def aclose(self) -> None:
        """Release no resources in the in-memory provider."""


def service(
    analyzer: FakeSchematicAnalyzer | None = None,
    store: FakeSchematicStore | None = None,
    *,
    limits: SchematicLimits | None = None,
    duplicate_total_timeout_seconds: float = 15.0,
    engine_installed: bool = True,
    render_enabled: bool = False,
    resource_pack: FakeResourcePack | None = None,
    render_request: RenderRequest | None = None,
    render_max_block_count: int = 400_000,
    render_max_bounding_volume: int = 2_000_000,
) -> tuple[Callable[..., SchematicService], FakeSchematicAnalyzer, FakeSchematicStore]:
    """Return an opener of the service, with its analyzer and store doubles.

    The store acts for whoever the service was last opened for, as each application's own store would,
    and seeds fixtures as the test worker until then.
    """
    analyzer = analyzer or FakeSchematicAnalyzer()
    store = store or FakeSchematicStore()
    store.actor = store.actor or TEST_WORKER.effective
    poisoned: set[str] = set()

    def open_for(*, actor: Actor) -> SchematicService:
        store.actor = actor
        previews = SchematicPreviewService(
            analyzer,
            store,
            store,
            engine_installed=engine_installed,
            render_enabled=render_enabled,
            resource_pack=resource_pack,
            render_request=render_request,
            render_max_block_count=render_max_block_count,
            render_max_bounding_volume=render_max_bounding_volume,
            poisoned=poisoned,
            actor=actor,
        )
        return SchematicService(
            analyzer,
            store,
            FakeVersionResolver(),
            previews=previews,
            permissions=PermissionService(uow_factory=permission_uow_factory(EmptyPermissionStore())),
            limits=limits,
            duplicates=DuplicateDetectionPolicy(total_timeout_seconds=duplicate_total_timeout_seconds),
            engine_installed=engine_installed,
            poisoned=poisoned,
            actor=actor,
        )

    return open_for, analyzer, store


def original_publication(*, public: bool = False) -> SchematicPublication:
    now = Instant.parse_iso("2026-08-11T12:00:00Z")
    if public:
        return SchematicPublication(
            visibility=SchematicVisibility.PUBLIC_DOWNLOAD,
            license=SchematicLicense.CC_BY_4_0,
            rights_attested_at=now,
            rights_attested_by_account_id=7,
            published_at=now,
        )
    return SchematicPublication(
        visibility=SchematicVisibility.REVIEWER_ONLY,
    )


async def test_private_attachment_reads_check_the_effective_actor() -> None:
    schematics, _, _ = service()
    owner = ActingContext.direct(UserActor(account_id=314))
    other = ActingContext.direct(UserActor(account_id=315))
    await schematics(actor=owner.effective).attach(7, IngestRequest(data=litematic_bytes(), filename="door.litematic"))

    assert await schematics(actor=other.effective).featured_for_build(7) is None
    assert await schematics(actor=other.effective).list_for_build(7) == []
    assert await schematics(actor=owner.effective).featured_for_build(7) is not None
    assert len(await schematics(actor=owner.effective).list_for_build(7)) == 1


def test_publication_requires_rights_and_no_content_rewriting() -> None:
    now = Instant.parse_iso("2026-08-11T12:00:00Z")

    with pytest.raises(DataIntegrityError, match="license and rights"):
        SchematicPublication(visibility=SchematicVisibility.PUBLIC_DOWNLOAD)
    assert original_publication(public=True).is_public_downloadable is True
    assert SchematicLicense.CC_BY_NC_4_0.uri == "https://creativecommons.org/licenses/by-nc/4.0/"
    assert (
        SchematicPublication(
            visibility=SchematicVisibility.PUBLIC_DOWNLOAD,
            license=SchematicLicense.CC0_1_0,
            rights_attested_at=now,
            rights_attested_by_account_id=7,
        ).is_public_downloadable
        is False
    )


async def test_ingest_stores_bytes_and_passes_the_sniffed_format_to_the_analyzer() -> None:
    schematics, analyzer, store = service()
    data = litematic_bytes()

    ingested = await schematics(actor=WorkerActor(worker_name="test-worker")).ingest(
        IngestRequest(data=data, filename="door.litematic")
    )

    assert store.files[ingested.sha256] == data
    assert analyzer.analyze_calls == [(data, SchematicFormat.LITEMATIC, True)]


async def test_public_content_requires_the_build_attachment_and_complete_publication() -> None:
    schematics, _analyzer, store = service()
    digest = await store.put_file(b"stored", source_format=SchematicFormat.SPONGE_SCHEM)
    public_id = await store.record_analysis(
        7, digest, make_analysis(), primary=True, publication=original_publication(public=True)
    )

    download = await schematics(actor=WorkerActor(worker_name="test-worker")).public_download(7, public_id)

    assert download.content == b"stored"
    # Carried on the result rather than asserted in the route: the domain already
    # guarantees a public attachment has a license.
    assert download.license is SchematicLicense.CC_BY_4_0
    assert download.source_format is make_analysis().metrics.source_format
    with pytest.raises(SchematicNotFoundError):
        await schematics(actor=WorkerActor(worker_name="test-worker")).public_download(8, public_id)

    view_only = replace(original_publication(public=True), visibility=SchematicVisibility.PUBLIC_VIEW, license=None)
    view_id = await store.record_analysis(9, digest, make_analysis(), primary=True, publication=view_only)
    reader = schematics(actor=AnonymousActor())
    assert await reader.public_view(9, view_id) == b"stored"
    with pytest.raises(SchematicNotFoundError):
        await reader.public_download(9, view_id)

    private_id = await store.record_analysis(7, digest, make_analysis(), primary=False)
    with pytest.raises(SchematicNotFoundError):
        await reader.public_view(7, private_id)
    with pytest.raises(SchematicNotFoundError):
        await schematics(actor=WorkerActor(worker_name="test-worker")).public_download(7, private_id)


async def test_ingest_refuses_an_oversized_upload_before_reaching_the_analyzer() -> None:
    schematics, analyzer, _ = service(limits=SchematicLimits(max_upload_bytes=8))

    with pytest.raises(SchematicTooLargeError):
        await schematics(actor=WorkerActor(worker_name="test-worker")).ingest(
            IngestRequest(data=litematic_bytes(b"\x00" * 512), filename="door.litematic")
        )

    assert analyzer.analyze_calls == []


async def test_ingest_refuses_a_decompression_bomb_before_reaching_the_analyzer() -> None:
    bomb = zlib.compress(b"\x00" * (4 * 1024 * 1024))
    schematics, analyzer, _ = service(limits=SchematicLimits(max_inflated_bytes=1024))

    with pytest.raises(DecompressionBudgetExceededError):
        await schematics(actor=WorkerActor(worker_name="test-worker")).ingest(
            IngestRequest(data=bomb, filename="door.litematic")
        )

    assert analyzer.analyze_calls == []


async def test_a_file_that_crashed_a_worker_is_never_analyzed_a_second_time() -> None:
    """Retrying a payload that just killed a process is how a crash loop starts."""
    crash = SchematicWorkerCrashedError(operation="analyze", exit_code=-9)
    schematics, analyzer, _ = service(FakeSchematicAnalyzer(failure=crash))
    request = IngestRequest(data=litematic_bytes(), filename="poison.litematic")

    with pytest.raises(SchematicWorkerCrashedError):
        await schematics(actor=WorkerActor(worker_name="test-worker")).ingest(request)
    with pytest.raises(InvalidSchematicError):
        await schematics(actor=WorkerActor(worker_name="test-worker")).ingest(request)

    assert len(analyzer.analyze_calls) == 1


async def test_duplicate_detection_reports_a_byte_identical_file_without_comparing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    schematics, analyzer, store = service()
    request = IngestRequest(data=litematic_bytes(), filename="door.litematic")
    await schematics(actor=WorkerActor(worker_name="test-worker")).attach(7, request)

    duplicate = await schematics(actor=WorkerActor(worker_name="test-worker")).ingest(request)
    get_file = AsyncMock(wraps=store.get_file)
    monkeypatch.setattr(store, "get_file", get_file)
    matches = await schematics(actor=WorkerActor(worker_name="test-worker")).find_duplicates(duplicate)

    get_file.assert_not_awaited()

    assert [(match.build_id, match.tier) for match in matches] == [(7, "identical")]
    assert analyzer.compare_calls == []


async def test_convert_resolves_a_version_label_to_a_data_version() -> None:
    schematics, analyzer, store = service()
    await schematics(actor=WorkerActor(worker_name="test-worker")).attach(
        3, IngestRequest(data=litematic_bytes(), filename="door.litematic")
    )
    store.files[store.records[0][1]] = litematic_bytes()

    await schematics(actor=WorkerActor(worker_name="test-worker")).convert(
        3, ConvertRequest(target_format=SchematicFormat.LITEMATIC, target_version="Java 1.16.5")
    )

    assert analyzer.convert_calls == [(SchematicFormat.LITEMATIC, 2586)]


async def test_an_instance_without_the_engine_reports_unavailable_rather_than_failing_late() -> None:
    schematics, analyzer, _ = service(engine_installed=False)

    assert schematics(actor=WorkerActor(worker_name="test-worker")).available is False
    assert (await schematics(actor=WorkerActor(worker_name="test-worker")).capabilities()).available is False
    with pytest.raises(SchematicSupportUnavailableError):
        await schematics(actor=WorkerActor(worker_name="test-worker")).ingest(
            IngestRequest(data=litematic_bytes(), filename="door.litematic")
        )
    assert analyzer.analyze_calls == []


async def test_render_prepares_png_then_reuses_the_persisted_recipe() -> None:
    schematics, analyzer, _ = service(render_enabled=True, resource_pack=FakeResourcePack())
    await schematics(actor=WorkerActor(worker_name="test-worker")).attach(
        7, IngestRequest(data=litematic_bytes(), filename="door.litematic"), publication=original_publication()
    )

    prepared = await schematics(actor=WorkerActor(worker_name="test-worker")).prepare_render(7)

    assert isinstance(prepared, FreshRender)
    assert prepared.png == analyzer.render_output
    assert analyzer.render_calls[0][2] == VerifiedResourcePack.from_bytes(b"resource-pack")
    assert (
        await schematics(actor=WorkerActor(worker_name="test-worker")).publish_fresh_preview(
            prepared, "https://cdn.example/render.png", "renders/recipe.png"
        )
        is not None
    )

    cached = await schematics(actor=WorkerActor(worker_name="test-worker")).prepare_render(7)
    assert isinstance(cached, CachedRender)
    assert cached.url == "https://cdn.example/render.png"
    assert len(analyzer.render_calls) == 1


async def test_render_worker_crash_is_retried_by_the_durable_queue() -> None:
    """Propagate the initial crash, then refuse the same bytes across builds in this service instance.

    The durable queue is not exercised here; repeated service calls check the poisoned-file guard.
    """
    analyzer = FakeSchematicAnalyzer()
    schematics, _, store = service(analyzer, render_enabled=True, resource_pack=FakeResourcePack())
    await schematics(actor=WorkerActor(worker_name="test-worker")).attach(
        7, IngestRequest(data=litematic_bytes(), filename="door.litematic"), publication=original_publication()
    )
    analyzer.failure = SchematicWorkerCrashedError(operation="render", exit_code=-9)

    with pytest.raises(SchematicWorkerCrashedError):
        await schematics(actor=WorkerActor(worker_name="test-worker")).prepare_render(7)
    assert await schematics(actor=WorkerActor(worker_name="test-worker")).prepare_render(7) == SkippedRender(
        RenderSkipReason.POISONED_FILE
    )
    await store.record_analysis(
        8, store.records[0][1], analyzer.analysis, primary=True, publication=original_publication()
    )
    assert await schematics(actor=WorkerActor(worker_name="test-worker")).prepare_render(8) == SkippedRender(
        RenderSkipReason.POISONED_FILE
    )
    assert len(analyzer.render_calls) == 1


async def test_rendering_now_serves_the_recipe_the_queue_already_rendered() -> None:
    """Asking for the default view must not re-render the preview the build already has."""
    schematics, analyzer, store = service(render_enabled=True, resource_pack=FakeResourcePack())
    await schematics(actor=WorkerActor(worker_name="test-worker")).attach(
        7, IngestRequest(data=litematic_bytes(), filename="door.litematic"), publication=original_publication()
    )
    prepared = await schematics(actor=WorkerActor(worker_name="test-worker")).prepare_render(7)
    assert isinstance(prepared, FreshRender)
    await schematics(actor=WorkerActor(worker_name="test-worker")).publish_fresh_preview(
        prepared, "https://cdn.example/render.png", "renders/recipe.png"
    )
    store.render_content[prepared.recipe_hash] = b"\x89PNG\r\n\x1a\ncached"

    rendered = await schematics(actor=WorkerActor(worker_name="test-worker")).render_now(7)

    assert rendered.png == b"\x89PNG\r\n\x1a\ncached"
    assert rendered.recipe_hash == prepared.recipe_hash
    assert rendered.from_cache is True
    assert len(analyzer.render_calls) == 1


async def test_a_chosen_control_times_a_public_door() -> None:
    cycle = DoorCycle((ControlUse(0, (12, 5, -3)), ControlUse(14, (12, 5, -3))), opening_time=6, closing_time=7)
    schematics, analyzer, store = service()
    worker = schematics(actor=UserActor(account_id=1, is_bot_owner=True))
    await worker.attach(
        7,
        IngestRequest(data=litematic_bytes(), filename="door.litematic"),
        publication=original_publication(public=True),
    )

    with pytest.raises(InvalidSchematicError):
        await worker.measure_door(7, 1, (12, 5, -3))
    assert store.door_cycles == {}

    analyzer.analysis = replace(analyzer.analysis, door=DoorDetection(cycle=cycle))
    assert await worker.measure_door(7, 1, (12, 5, -3)) == cycle
    assert analyzer.door_controls[-1] == (12, 5, -3)
    assert store.door_cycles == {1: cycle}
