"""Schematic application service tests."""

import gzip
import logging
import zlib
from collections.abc import Callable
from dataclasses import replace
from unittest.mock import AsyncMock

import anyio
import pytest
from whenever import Instant

from squid.core.actors import ActingContext, Actor, UserActor, WorkerActor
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
from squid.core.schematics.application.services import summarise_losses
from squid.core.schematics.domain.doors.detection import DoorDetection
from squid.core.schematics.domain.models import (
    SCHEMATIC_FILE_SCHEMA_MAX_BYTES,
    AutostackLattice,
    FingerprintPreset,
    SchematicAnalysis,
    SchematicComparison,
    SchematicFormat,
    SchematicLicense,
    SchematicLimits,
    SchematicVisibility,
    VersionLossEntry,
)
from squid.core.schematics.domain.values import RgbaColor, VerifiedResourcePack
from squid.core.schematics.errors import (
    DecompressionBudgetExceededError,
    InvalidSchematicError,
    SchematicNotFoundError,
    SchematicRenderRefusedError,
    SchematicRenderUnavailableError,
    SchematicSupportUnavailableError,
    SchematicTooLargeError,
    SchematicWorkerCrashedError,
)
from squid_i18n import NEUTRAL, discord_text, resolve_text, source_text
from tests.support.database import TEST_WORKER
from tests.support.permissions import permission_uow_factory
from tests.unit.api.fakes import EmptyPermissionStore
from tests.unit.schematics.fakes import (
    FakeSchematicAnalyzer,
    FakeSchematicStore,
    FakeVersionResolver,
    make_analysis,
)


def test_loss_summary_keeps_formatting_and_literal_report_values() -> None:
    losses = [VersionLossEntry("1.20", "block", "Loss", "a`b", "**literal** @everyone")]

    summary = summarise_losses(losses)

    assert (
        discord_text(resolve_text(summary, NEUTRAL)) == r"• **Loss** `` a`b `` — \*\*literal\*\* @" + "\u200beveryone"
    )
    assert source_text(summary, format="plain") == "• Loss a`b — **literal** @everyone"


def test_loss_summary_reports_omitted_entries() -> None:
    losses = [VersionLossEntry("1.20", "block", "Loss", "", "Unsupported block")] * 3

    summary = source_text(summarise_losses(losses, limit=1), format="plain")

    assert summary == "• Loss block — Unsupported block\n• …and 2 more."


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


def test_default_upload_budgets_match_the_public_plugin_contract() -> None:
    limits = SchematicLimits()

    assert limits.max_upload_bytes == SCHEMATIC_FILE_SCHEMA_MAX_BYTES
    assert limits.max_inflated_bytes == 64 * 1024 * 1024
    assert limits.max_allocated_volume == 20_000_000
    assert limits.max_axis_length == 512


async def test_record_preserves_provider_neutral_uploader_account_identity() -> None:
    schematics, _, store = service()

    await schematics(actor=UserActor(account_id=314)).attach(
        7, IngestRequest(data=litematic_bytes(), filename="door.litematic")
    )

    assert store.uploaded_by_account_ids == [314]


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
    assert SchematicLicense.CC_BY_NC_SA_4_0.uri == "https://creativecommons.org/licenses/by-nc-sa/4.0/"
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


@pytest.mark.parametrize("worker_available", [True, False])
async def test_piston_upload_keeps_static_analysis_when_testing_its_control(worker_available: bool) -> None:
    analysis = make_analysis()
    analysis = replace(analysis, metrics=replace(analysis.metrics, block_counts={"minecraft:sticky_piston": 1}))
    schematics, analyzer, _ = service(FakeSchematicAnalyzer(analysis))
    measured = DoorDetection(reason="Several possible door controls were found.")
    detect = AsyncMock(
        return_value=measured, side_effect=None if worker_available else SchematicSupportUnavailableError()
    )
    analyzer.detect_door = detect
    data = litematic_bytes()

    ingested = await schematics(actor=WorkerActor(worker_name="test-worker")).ingest(
        IngestRequest(data=data, filename="door.litematic")
    )

    detect.assert_awaited_once_with(data, source_format=SchematicFormat.LITEMATIC)
    assert ingested.analysis.metrics == analysis.metrics
    assert ingested.analysis.door == (
        measured if worker_available else DoorDetection(reason="Door simulation was unavailable.")
    )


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

    private_id = await store.record_analysis(7, digest, make_analysis(), primary=False)
    with pytest.raises(SchematicNotFoundError):
        await schematics(actor=WorkerActor(worker_name="test-worker")).public_download(7, private_id)


async def test_public_listing_hides_legacy_and_withdrawn_attachments() -> None:
    schematics, _analyzer, store = service()
    digest = await store.put_file(b"stored", source_format=SchematicFormat.SPONGE_SCHEM)
    public = original_publication(public=True)
    await store.record_analysis(7, digest, make_analysis(), primary=True, publication=public)
    await store.record_analysis(7, digest, make_analysis(), primary=False)
    await store.record_analysis(
        7,
        digest,
        make_analysis(),
        primary=False,
        publication=SchematicPublication(
            visibility=public.visibility,
            license=public.license,
            rights_attested_at=public.rights_attested_at,
            rights_attested_by_account_id=public.rights_attested_by_account_id,
            published_at=public.published_at,
            withdrawn_at=Instant.parse_iso("2026-08-11T13:00:00Z"),
        ),
    )

    assert [
        item.id for item in await schematics(actor=WorkerActor(worker_name="test-worker")).list_public_for_build(7)
    ] == [1]
    page = await schematics(actor=WorkerActor(worker_name="test-worker")).list_public_page(7)
    assert [item.id for item in page.items] == [1]
    assert page.total == 1


async def test_two_public_attachments_download_while_only_the_featured_one_supplies_preview() -> None:
    schematics, _analyzer, store = service(render_enabled=True, resource_pack=FakeResourcePack())
    publication = original_publication(public=True)
    first_digest = await store.put_file(b"featured", source_format=SchematicFormat.LITEMATIC)
    second_digest = await store.put_file(b"secondary", source_format=SchematicFormat.LITEMATIC)
    featured_id = await store.record_analysis(7, first_digest, make_analysis(), primary=True, publication=publication)
    secondary_id = await store.record_analysis(
        7, second_digest, make_analysis(), primary=False, publication=publication
    )

    assert [
        item.id for item in await schematics(actor=WorkerActor(worker_name="test-worker")).list_public_for_build(7)
    ] == [featured_id, secondary_id]
    assert (
        await schematics(actor=WorkerActor(worker_name="test-worker")).public_download(7, featured_id)
    ).content == b"featured"
    assert (
        await schematics(actor=WorkerActor(worker_name="test-worker")).public_download(7, secondary_id)
    ).content == b"secondary"
    preview = await schematics(actor=WorkerActor(worker_name="test-worker")).prepare_render(7)
    assert isinstance(preview, FreshRender)
    assert preview.schematic_id == featured_id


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


async def test_ingest_refuses_bytes_that_are_not_a_schematic_however_they_are_named() -> None:
    schematics, analyzer, _ = service()

    with pytest.raises(InvalidSchematicError):
        await schematics(actor=WorkerActor(worker_name="test-worker")).ingest(
            IngestRequest(data=gzip.compress(b"not nbt at all"), filename="door.litematic")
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


async def test_attach_records_the_analysis_against_the_build() -> None:
    schematics, _, store = service()

    await schematics(actor=WorkerActor(worker_name="test-worker")).attach(
        7, IngestRequest(data=litematic_bytes(), filename="door.litematic")
    )

    build_id, _, analysis, primary = store.records[0]
    assert (build_id, primary) == (7, True)
    assert analysis.fingerprints.shape == "shape-hash"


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


async def test_duplicate_detection_uses_shape_as_the_moved_or_rotated_identity() -> None:
    schematics, analyzer, _ = service()
    await schematics(actor=WorkerActor(worker_name="test-worker")).attach(
        7, IngestRequest(data=litematic_bytes(), filename="original.litematic")
    )

    moved = await schematics(actor=WorkerActor(worker_name="test-worker")).ingest(
        IngestRequest(data=litematic_bytes(b"\x00"), filename="moved.litematic")
    )
    matches = await schematics(actor=WorkerActor(worker_name="test-worker")).find_duplicates(moved)

    assert [(match.build_id, match.tier) for match in matches] == [(7, "structural-match")]
    assert analyzer.compare_calls == []


async def test_duplicate_detection_compares_only_shortlisted_near_matches() -> None:
    analyzer = FakeSchematicAnalyzer(make_analysis(shape="new-shape"))
    schematics, _, store = service(analyzer)
    candidate_data = b"candidate"
    candidate_digest = await store.put_file(candidate_data, source_format=SchematicFormat.LITEMATIC)
    await store.record_analysis(7, candidate_digest, make_analysis(shape="old-shape", block_count=43), primary=True)
    analyzer.comparisons[candidate_data] = SchematicComparison(
        preset=FingerprintPreset.SHAPE,
        identical=False,
        footprint_distance=0.5,
        summary='{"changed":1}',
    )

    uploaded = await schematics(actor=WorkerActor(worker_name="test-worker")).ingest(
        IngestRequest(data=litematic_bytes(), filename="new.litematic")
    )
    matches = await schematics(actor=WorkerActor(worker_name="test-worker")).find_duplicates(uploaded)

    assert [(match.build_id, match.tier, match.footprint_distance) for match in matches] == [(7, "near", 0.5)]
    assert matches[0].detail == '{"changed":1}'
    assert len(analyzer.compare_calls) == 1
    assert analyzer.compare_calls[0][2] is FingerprintPreset.SHAPE
    assert analyzer.compare_calls[0][3] is not None


async def test_duplicate_detection_returns_known_matches_when_a_download_stalls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    schematics, analyzer, store = service(duplicate_total_timeout_seconds=0.01)
    worker = schematics(actor=TEST_WORKER.effective)
    request = IngestRequest(data=litematic_bytes(), filename="original.litematic")
    await worker.attach(7, request)
    candidate = await store.put_file(b"candidate", source_format=SchematicFormat.LITEMATIC)
    await store.record_analysis(8, candidate, make_analysis(shape="other-shape"), primary=True)
    upload = await worker.ingest(request)

    async def stalled_download(digest: str) -> bytes:
        await anyio.sleep_forever()
        raise AssertionError(digest)

    monkeypatch.setattr(store, "get_file", stalled_download)
    with anyio.fail_after(2):
        matches = await worker.find_duplicates(upload)

    assert [(match.build_id, match.tier) for match in matches] == [(7, "identical")]
    assert analyzer.compare_calls == []


async def test_duplicate_detection_discards_comparisons_beyond_the_near_threshold() -> None:
    analyzer = FakeSchematicAnalyzer(make_analysis(shape="new-shape"))
    schematics, _, store = service(analyzer)
    candidate_data = b"candidate"
    candidate_digest = await store.put_file(candidate_data, source_format=SchematicFormat.LITEMATIC)
    await store.record_analysis(7, candidate_digest, make_analysis(shape="old-shape"), primary=True)
    analyzer.comparisons[candidate_data] = SchematicComparison(
        preset=FingerprintPreset.SHAPE,
        identical=False,
        footprint_distance=1.01,
    )

    uploaded = await schematics(actor=WorkerActor(worker_name="test-worker")).ingest(
        IngestRequest(data=litematic_bytes(), filename="new.litematic")
    )

    assert await schematics(actor=WorkerActor(worker_name="test-worker")).find_duplicates(uploaded) == []


async def test_record_attaches_an_analysis_produced_before_the_build_existed() -> None:
    """The submission flow analyzes first so it can prefill the form, and records after."""
    schematics, _, store = service()
    request = IngestRequest(data=litematic_bytes(), filename="door.litematic")
    ingested = await schematics(actor=WorkerActor(worker_name="test-worker")).ingest(request)

    await schematics(actor=WorkerActor(worker_name="test-worker")).record(11, ingested, request, primary=False)

    assert store.records == [(11, ingested.sha256, ingested.analysis, False)]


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


async def test_convert_refuses_a_version_it_has_no_data_version_for() -> None:
    schematics, _, _ = service()
    await schematics(actor=WorkerActor(worker_name="test-worker")).attach(
        3, IngestRequest(data=litematic_bytes(), filename="door.litematic")
    )

    with pytest.raises(InvalidSchematicError):
        await schematics(actor=WorkerActor(worker_name="test-worker")).convert(
            3, ConvertRequest(target_format=SchematicFormat.LITEMATIC, target_version="Java 1.7.10")
        )


async def test_convert_reports_a_build_with_no_schematic() -> None:
    schematics, _, _ = service()

    with pytest.raises(SchematicNotFoundError):
        await schematics(actor=WorkerActor(worker_name="test-worker")).convert(
            404, ConvertRequest(target_format=SchematicFormat.LITEMATIC)
        )


async def test_an_instance_without_the_engine_reports_unavailable_rather_than_failing_late() -> None:
    schematics, analyzer, _ = service(engine_installed=False)

    assert schematics(actor=WorkerActor(worker_name="test-worker")).available is False
    assert (await schematics(actor=WorkerActor(worker_name="test-worker")).capabilities()).available is False
    with pytest.raises(SchematicSupportUnavailableError):
        await schematics(actor=WorkerActor(worker_name="test-worker")).ingest(
            IngestRequest(data=litematic_bytes(), filename="door.litematic")
        )
    assert analyzer.analyze_calls == []


async def test_attaching_a_second_schematic_can_leave_the_first_primary() -> None:
    schematics, _, store = service(FakeSchematicAnalyzer(make_analysis(shape="other")))
    await schematics(actor=WorkerActor(worker_name="test-worker")).attach(
        5, IngestRequest(data=litematic_bytes(), filename="a.litematic")
    )

    await schematics(actor=WorkerActor(worker_name="test-worker")).attach(
        5, IngestRequest(data=litematic_bytes(b"\x00"), filename="b.litematic"), primary=False
    )

    assert [record[3] for record in store.records] == [True, False]
    primary = await schematics(actor=WorkerActor(worker_name="test-worker")).featured_for_build(5)
    assert primary is not None
    assert primary.original_filename == "a.litematic"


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


async def test_render_names_the_reason_a_build_is_skipped() -> None:
    """The durable worker and moderator surfaces both need the reason, not just "nothing"."""
    schematics, analyzer, _ = service(render_enabled=True, resource_pack=FakeResourcePack())
    await schematics(actor=WorkerActor(worker_name="test-worker")).attach(
        7, IngestRequest(data=litematic_bytes(), filename="legacy.litematic")
    )

    assert await schematics(actor=WorkerActor(worker_name="test-worker")).prepare_render(404) == SkippedRender(
        RenderSkipReason.NO_PRIMARY_SCHEMATIC
    )
    assert isinstance(await schematics(actor=WorkerActor(worker_name="test-worker")).prepare_render(7), FreshRender)
    assert len(analyzer.render_calls) == 1


async def test_render_is_skipped_wholesale_when_previews_are_disabled() -> None:
    schematics, analyzer, _ = service(resource_pack=FakeResourcePack())
    await schematics(actor=WorkerActor(worker_name="test-worker")).attach(
        7, IngestRequest(data=litematic_bytes(), filename="door.litematic"), publication=original_publication()
    )

    assert await schematics(actor=WorkerActor(worker_name="test-worker")).prepare_render(7) == SkippedRender(
        RenderSkipReason.RENDERING_DISABLED
    )
    assert analyzer.render_calls == []


async def test_render_is_skipped_when_the_stored_file_has_gone_missing() -> None:
    schematics, analyzer, store = service(render_enabled=True, resource_pack=FakeResourcePack())
    await schematics(actor=WorkerActor(worker_name="test-worker")).attach(
        7, IngestRequest(data=litematic_bytes(), filename="door.litematic"), publication=original_publication()
    )
    store.files.clear()

    assert await schematics(actor=WorkerActor(worker_name="test-worker")).prepare_render(7) == SkippedRender(
        RenderSkipReason.MISSING_FILE
    )
    assert analyzer.render_calls == []


async def test_permanent_render_skips_do_not_acquire_unavailable_render_resources() -> None:
    pack = FakeResourcePack(failure=SchematicRenderUnavailableError("pack unavailable"))
    schematics, _, store = service(render_enabled=True, resource_pack=pack)

    assert await schematics(actor=WorkerActor(worker_name="test-worker")).prepare_render(404) == SkippedRender(
        RenderSkipReason.NO_PRIMARY_SCHEMATIC
    )

    await schematics(actor=WorkerActor(worker_name="test-worker")).attach(
        8,
        IngestRequest(data=litematic_bytes(b"\x00"), filename="missing.litematic"),
        publication=original_publication(),
    )
    stored = await schematics(actor=WorkerActor(worker_name="test-worker")).featured_for_build(8)
    assert stored is not None
    store.files.pop(stored.file_sha256)
    assert await schematics(actor=WorkerActor(worker_name="test-worker")).prepare_render(8) == SkippedRender(
        RenderSkipReason.MISSING_FILE
    )
    assert pack.load_calls == 0


async def test_explaining_a_render_skip_costs_nothing(caplog: pytest.LogCaptureFixture) -> None:
    """A moderator asking about a build must not set a render going to get an answer."""
    schematics, analyzer, _ = service(render_enabled=True, resource_pack=FakeResourcePack())
    await schematics(actor=WorkerActor(worker_name="test-worker")).attach(
        7, IngestRequest(data=litematic_bytes(), filename="legacy.litematic")
    )
    stored = await schematics(actor=WorkerActor(worker_name="test-worker")).featured_for_build(7)
    assert stored is not None

    with caplog.at_level(logging.INFO, logger="squid.core.schematics.application.preview_service"):
        assert await schematics(actor=WorkerActor(worker_name="test-worker")).explain_render_skip(stored) is None

    assert analyzer.render_calls == []
    assert analyzer.capabilities_calls == 0
    assert caplog.records == []


async def test_an_original_schematic_within_budget_has_no_skip_to_explain() -> None:
    schematics, _, _ = service(render_enabled=True, resource_pack=FakeResourcePack())
    await schematics(actor=WorkerActor(worker_name="test-worker")).attach(
        7, IngestRequest(data=litematic_bytes(), filename="door.litematic"), publication=original_publication()
    )
    stored = await schematics(actor=WorkerActor(worker_name="test-worker")).featured_for_build(7)
    assert stored is not None

    assert await schematics(actor=WorkerActor(worker_name="test-worker")).explain_render_skip(stored) is None


async def test_explaining_a_render_skip_reports_a_missing_source_without_acquiring_resources() -> None:
    pack = FakeResourcePack(failure=SchematicRenderUnavailableError("pack unavailable"))
    schematics, _, store = service(render_enabled=True, resource_pack=pack)
    await schematics(actor=WorkerActor(worker_name="test-worker")).attach(
        7, IngestRequest(data=litematic_bytes(), filename="door.litematic"), publication=original_publication()
    )
    stored = await schematics(actor=WorkerActor(worker_name="test-worker")).featured_for_build(7)
    assert stored is not None
    store.files.clear()

    assert (
        await schematics(actor=WorkerActor(worker_name="test-worker")).explain_render_skip(stored)
        is RenderSkipReason.MISSING_FILE
    )
    assert pack.load_calls == 0


async def test_render_recipe_includes_the_schematic_content_identity() -> None:
    schematics, _, _ = service(render_enabled=True, resource_pack=FakeResourcePack())
    await schematics(actor=WorkerActor(worker_name="test-worker")).attach(
        7, IngestRequest(data=litematic_bytes(), filename="first.litematic"), publication=original_publication()
    )
    await schematics(actor=WorkerActor(worker_name="test-worker")).attach(
        8, IngestRequest(data=litematic_bytes(b"\x00"), filename="second.litematic"), publication=original_publication()
    )

    first = await schematics(actor=WorkerActor(worker_name="test-worker")).prepare_render(7)
    second = await schematics(actor=WorkerActor(worker_name="test-worker")).prepare_render(8)

    assert isinstance(first, FreshRender)
    assert isinstance(second, FreshRender)
    assert first.recipe_hash != second.recipe_hash


async def test_render_recipe_is_stable_and_invalidated_by_camera_or_pack_identity() -> None:
    store = FakeSchematicStore()
    baseline, _, _ = service(store=store, render_enabled=True, resource_pack=FakeResourcePack(b"pack-a"))
    await baseline(actor=WorkerActor(worker_name="test-worker")).attach(
        7, IngestRequest(data=litematic_bytes(), filename="door.litematic"), publication=original_publication()
    )
    same, _, _ = service(store=store, render_enabled=True, resource_pack=FakeResourcePack(b"pack-a"))
    camera, _, _ = service(
        store=store,
        render_enabled=True,
        resource_pack=FakeResourcePack(b"pack-a"),
        render_request=RenderRequest(background=RgbaColor(0.1, 0.2, 0.3, 0.4)),
    )
    pack, _, _ = service(store=store, render_enabled=True, resource_pack=FakeResourcePack(b"pack-b"))

    baseline_render = await baseline(actor=WorkerActor(worker_name="test-worker")).prepare_render(7)
    same_render = await same(actor=WorkerActor(worker_name="test-worker")).prepare_render(7)
    camera_render = await camera(actor=WorkerActor(worker_name="test-worker")).prepare_render(7)
    pack_render = await pack(actor=WorkerActor(worker_name="test-worker")).prepare_render(7)

    assert isinstance(baseline_render, FreshRender)
    assert isinstance(same_render, FreshRender)
    assert isinstance(camera_render, FreshRender)
    assert isinstance(pack_render, FreshRender)
    assert same_render.recipe_hash == baseline_render.recipe_hash
    assert camera_render.recipe_hash != baseline_render.recipe_hash
    assert pack_render.recipe_hash != baseline_render.recipe_hash


@pytest.mark.parametrize(
    ("analysis", "reason"),
    [
        (make_analysis(block_count=401), RenderSkipReason.OVER_BLOCK_BUDGET),
        (make_analysis(dimensions=(10, 10, 11)), RenderSkipReason.OVER_VOLUME_BUDGET),
    ],
)
async def test_render_skips_a_schematic_over_a_budget(
    analysis: SchematicAnalysis, reason: RenderSkipReason, caplog: pytest.LogCaptureFixture
) -> None:
    analyzer = FakeSchematicAnalyzer(analysis)
    schematics, _, _ = service(
        analyzer,
        render_enabled=True,
        resource_pack=FakeResourcePack(),
        render_max_block_count=400,
        render_max_bounding_volume=1000,
    )
    await schematics(actor=WorkerActor(worker_name="test-worker")).attach(
        7, IngestRequest(data=litematic_bytes(), filename="door.litematic"), publication=original_publication()
    )

    with caplog.at_level(logging.INFO, logger="squid.core.schematics.application.preview_service"):
        assert await schematics(actor=WorkerActor(worker_name="test-worker")).prepare_render(7) == SkippedRender(reason)

    assert analyzer.render_calls == []
    assert vars(caplog.records[-1])["squid.build.id"] == 7
    assert vars(caplog.records[-1])["squid.schematic.format"] == "litematic"
    assert vars(caplog.records[-1])["squid.schematic.operation"] == "render"
    assert vars(caplog.records[-1])["squid.schematic.render_skip_reason"] == reason.value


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


async def test_a_renderer_that_does_not_return_a_png_is_an_operational_failure() -> None:
    """A non-PNG payload is a broken renderer, not a build the queue should give up on."""
    analyzer = FakeSchematicAnalyzer()
    analyzer.render_output = b"<html>not a png</html>"
    schematics, _, _ = service(analyzer, render_enabled=True, resource_pack=FakeResourcePack())
    await schematics(actor=WorkerActor(worker_name="test-worker")).attach(
        7, IngestRequest(data=litematic_bytes(), filename="door.litematic"), publication=original_publication()
    )

    with pytest.raises(SchematicRenderUnavailableError):
        await schematics(actor=WorkerActor(worker_name="test-worker")).prepare_render(7)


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


async def test_rendering_now_with_a_different_camera_renders_a_different_recipe() -> None:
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

    rendered = await schematics(actor=WorkerActor(worker_name="test-worker")).render_now(
        7, request=schematics(actor=WorkerActor(worker_name="test-worker")).render_recipe(yaw=45.0)
    )

    assert rendered.from_cache is False
    assert rendered.png == analyzer.render_output
    assert rendered.recipe_hash != prepared.recipe_hash
    assert analyzer.render_calls[-1][1].yaw == 45.0
    # The overridden camera keeps everything the deployment configured around it.
    assert analyzer.render_calls[-1][1].width == prepared.width


async def test_rendering_now_refuses_with_the_reason_rather_than_a_blank_image() -> None:
    schematics, analyzer, _ = service(render_enabled=True, resource_pack=FakeResourcePack(), render_max_block_count=0)
    await schematics(actor=WorkerActor(worker_name="test-worker")).attach(
        7, IngestRequest(data=litematic_bytes(), filename="legacy.litematic")
    )

    with pytest.raises(SchematicRenderRefusedError) as refusal:
        await schematics(actor=WorkerActor(worker_name="test-worker")).render_now(7)

    assert refusal.value.reason == RenderSkipReason.OVER_BLOCK_BUDGET.value
    assert refusal.value.public_context == {"reason": "over_block_budget"}
    # The sentence a user is shown is the skip reason's own, not a generic conflict message.
    assert refusal.value.public_detail() == RenderSkipReason.OVER_BLOCK_BUDGET.description.resolve()
    assert analyzer.render_calls == []


async def test_rendering_now_reports_a_build_with_no_schematic_as_missing() -> None:
    schematics, _, _ = service(render_enabled=True, resource_pack=FakeResourcePack())

    with pytest.raises(SchematicNotFoundError):
        await schematics(actor=WorkerActor(worker_name="test-worker")).render_now(404)


async def test_rendering_now_is_unavailable_where_previews_are_disabled() -> None:
    """The refusal is operational, not a fact about the build, so it is not a skip reason."""
    schematics, analyzer, _ = service(resource_pack=FakeResourcePack())
    await schematics(actor=WorkerActor(worker_name="test-worker")).attach(
        7, IngestRequest(data=litematic_bytes(), filename="door.litematic"), publication=original_publication()
    )

    with pytest.raises(SchematicRenderUnavailableError):
        await schematics(actor=WorkerActor(worker_name="test-worker")).render_now(7)
    assert analyzer.render_calls == []


async def test_measure_timing_persists_evidence_without_editing_a_build() -> None:
    schematics, analyzer, store = service()
    await schematics(actor=WorkerActor(worker_name="test-worker")).attach(
        7, IngestRequest(data=litematic_bytes(), filename="door.litematic")
    )

    result = await schematics(actor=WorkerActor(worker_name="test-worker")).measure_timing(
        7, input_position=(12, 5, -3)
    )

    assert result is analyzer.simulation_output
    assert analyzer.simulate_calls[0][1].input_position == (12, 5, -3)
    assert store.simulations[1] is result


async def test_detect_lattice_returns_the_persisted_highest_coverage_candidate() -> None:
    lattice = AutostackLattice(
        mode="1d",
        vectors=((0, 3, 0),),
        coverage=0.97,
        cell_min=(0, 0, 0),
        cell_max=(2, 2, 6),
        region_min=(0, 0, 0),
        region_max=(2, 11, 6),
    )
    schematics, _, _ = service(FakeSchematicAnalyzer(make_analysis(lattice=lattice)))
    await schematics(actor=WorkerActor(worker_name="test-worker")).attach(
        7, IngestRequest(data=litematic_bytes(), filename="door.litematic")
    )

    assert await schematics(actor=WorkerActor(worker_name="test-worker")).detect_lattice(7) == lattice
