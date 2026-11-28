"""Call schematic route handlers directly to check attachment scoping and public response metadata."""

from collections.abc import Iterator
from dataclasses import replace
from typing import cast, override

import pytest
from litestar import Litestar, Request, Router
from litestar.types import HTTPScope
from whenever import Instant

from squid.api.dependencies import service_dependencies
from squid.api.security import Caller
from squid.api.v1.schematics import (
    get_schematic_content,
    list_build_schematics,
    render_build_schematic,
    router,
)
from squid.core.actors import ActingContext, AnonymousActor
from squid.core.builds.application import BuildQueryService
from squid.core.builds.domain import BuildStatus
from squid.core.builds.errors import BuildNotFoundError
from squid.core.builds.models import Build, DoorBuild
from squid.core.pagination import FIRST_PAGE, Page, PageSelector, offset_page
from squid.core.schematics.application import (
    RenderedSchematic,
    RenderRequest,
    RenderSkipReason,
    SchematicPublication,
    SchematicService,
    StoredSchematic,
)
from squid.core.schematics.application.attachments import AttachmentListSort, PublicSchematicDownload
from squid.core.schematics.domain import SchematicFormat, SchematicLicense, SchematicVisibility
from squid.core.schematics.errors import SchematicRenderRefusedError
from tests.unit.schematics.fakes import make_analysis


def api_request(*, root_path: str = "", forwarded_host: str = "attacker.example") -> Request:
    app = Litestar([Router(path="/v1", route_handlers=[router])], dependencies=service_dependencies())
    return Request(
        cast(
            HTTPScope,
            {
                "type": "http",
                "litestar_app": app,
                "root_path": root_path,
                "headers": [(b"x-forwarded-host", forwarded_host.encode())],
            },
        )
    )


def _public_publication() -> SchematicPublication:
    now = Instant.parse_iso("2026-08-11T12:00:00Z")
    return SchematicPublication(
        visibility=SchematicVisibility.PUBLIC_DOWNLOAD,
        license=SchematicLicense.CC_BY_4_0,
        rights_attested_at=now,
        rights_attested_by_account_id=7,
        published_at=now,
    )


@pytest.fixture(autouse=True)
def public_request_context() -> Iterator[None]:
    with ActingContext.direct(AnonymousActor()).scope():
        yield


class ConfirmedBuilds(BuildQueryService):
    def __init__(self) -> None:
        pass

    @override
    async def get_public(self, build_id: int, *, context: ActingContext) -> Build:
        if build_id != 7:
            raise BuildNotFoundError(build_id)
        return DoorBuild(
            id=build_id,
            submitter_account_id=1,
            submission_status=BuildStatus.APPROVED,
            versions=["1.21"],
            door_width=2,
            door_height=2,
            patterns=["Regular"],
            orientation="Door",
        )

    @override
    async def get(self, build_id: int, *, context: ActingContext) -> Build | None:
        return await self.get_public(build_id, context=context) if build_id == 7 else None


ANONYMOUS = Caller(kind="anonymous", subject="anonymous")


class PublicSchematics(SchematicService):
    def __init__(self, *, count: int = 1) -> None:
        self.stored = StoredSchematic(
            id=3,
            build_id=7,
            file_sha256="a" * 64,
            is_primary=True,
            original_filename="private-player-name.litematic",
            analysis=make_analysis(),
            publication=_public_publication(),
            attached_at=Instant.parse_iso("2026-08-11T12:00:00Z"),
        )
        self.items = tuple(replace(self.stored, id=self.stored.id + offset) for offset in range(count))

    @override
    async def list_public_page(
        self,
        build_id: int,
        *,
        context: ActingContext,
        selector: PageSelector = FIRST_PAGE,
        page_size: int = 50,
        sort: AttachmentListSort = AttachmentListSort.ID,
    ) -> Page[StoredSchematic]:
        items = self.items if build_id == 7 else ()
        return offset_page(items, offset=selector.offset, page_size=page_size)

    @override
    async def public_download(
        self, build_id: int, schematic_id: int, *, context: ActingContext
    ) -> PublicSchematicDownload:
        assert (build_id, schematic_id) == (7, 3)
        assert self.stored.publication.license is not None
        return PublicSchematicDownload(
            content=b"original-schematic",
            schematic=self.stored,
            license=self.stored.publication.license,
            source_format=self.stored.analysis.metrics.source_format,
        )


class RenderingSchematics(PublicSchematics):
    """Answer renders the way the service does: a configured recipe plus caller overrides."""

    def __init__(self, *, refusal: RenderSkipReason | None = None) -> None:
        super().__init__()
        self.configured = RenderRequest(width=1024, height=1024)
        self.rendered: list[RenderRequest] = []
        self._refusal = refusal

    @override
    def render_recipe(
        self,
        *,
        width: int | None = None,
        height: int | None = None,
        yaw: float | None = None,
        pitch: float | None = None,
        zoom: float | None = None,
    ) -> RenderRequest:
        base = self.configured
        return replace(
            base,
            width=base.width if width is None else width,
            height=base.height if height is None else height,
            yaw=base.yaw if yaw is None else yaw,
            pitch=base.pitch if pitch is None else pitch,
            zoom=base.zoom if zoom is None else zoom,
        )

    @override
    async def render_now(
        self, build_id: int, *, context: ActingContext, request: RenderRequest | None = None
    ) -> RenderedSchematic:
        assert build_id == 7
        if self._refusal is not None:
            raise SchematicRenderRefusedError(self._refusal.value, self._refusal.description)
        resolved = request or self.configured
        self.rendered.append(resolved)
        return RenderedSchematic(
            build_id=build_id,
            schematic_id=self.stored.id,
            recipe_hash="b" * 64,
            width=resolved.width,
            height=resolved.height,
            png=b"\x89PNG\r\n\x1a\nrendered",
            from_cache=False,
        )


async def test_a_render_with_no_parameters_asks_for_the_deployment_recipe() -> None:
    """Omitting every control has to hit the recipe the queue caches, not a route default."""
    schematics = RenderingSchematics()

    response = await render_build_schematic.fn(
        7,
        ConfirmedBuilds(),
        schematics,
    )

    assert schematics.rendered == [schematics.configured]
    assert response.content == b"\x89PNG\r\n\x1a\nrendered"
    assert response.media_type == "image/png"
    assert response.headers["ETag"] == f'"{"b" * 64}"'
    assert response.headers["Cache-Control"] == "public, max-age=300"
    assert response.headers["X-Content-Type-Options"] == "nosniff"


async def test_a_render_applies_only_the_controls_the_caller_named() -> None:
    schematics = RenderingSchematics()

    await render_build_schematic.fn(
        7,
        ConfirmedBuilds(),
        schematics,
        yaw=45.0,
    )

    assert schematics.rendered[0].yaw == 45.0
    assert schematics.rendered[0].width == schematics.configured.width


async def test_a_render_refusal_names_the_reason_in_public_context() -> None:
    schematics = RenderingSchematics(refusal=RenderSkipReason.OVER_BLOCK_BUDGET)

    with pytest.raises(SchematicRenderRefusedError) as refusal:
        await render_build_schematic.fn(
            7,
            ConfirmedBuilds(),
            schematics,
        )

    assert refusal.value.public_context == {"reason": "over_block_budget"}


async def test_public_metadata_omits_digest_and_original_filename() -> None:
    page = await list_build_schematics.fn(
        7,
        api_request(),
        ConfirmedBuilds(),
        PublicSchematics(),
        page_size=50,
        offset=None,
    )

    assert page.total == 1
    item = page.items[0].model_dump(mode="json")
    assert "sha256" not in item
    assert "filename" not in item
    assert item["license"] == "cc_by_4_0"
    assert item["download_url"] == "/v1/builds/7/schematics/3/content"


async def test_public_metadata_charts_blocks_by_name_with_the_rest_as_other() -> None:
    counts = {f"minecraft:block_{index:02}": 2 for index in range(11)}
    counts |= {"minecraft:lever[powered=true]": 3, "minecraft:lever[powered=false]": 4}
    schematics = PublicSchematics()
    schematics.items = (
        replace(
            schematics.stored,
            analysis=make_analysis(block_count=sum(counts.values()), block_counts=counts),
        ),
    )

    page = await list_build_schematics.fn(7, api_request(), ConfirmedBuilds(), schematics, page_size=50, offset=None)

    blocks = page.items[0].model_dump(mode="json")["blocks"]
    assert blocks["top"][0] == {"block": "minecraft:lever", "count": 7}
    assert len(blocks["top"]) == 10
    assert blocks["other"] == 4
    assert page.items[0].attached_at.isoformat() == "2026-08-11T12:00:00+00:00"


async def test_public_metadata_has_no_block_chart_for_files_analyzed_without_counts() -> None:
    page = await list_build_schematics.fn(
        7, api_request(), ConfirmedBuilds(), PublicSchematics(), page_size=50, offset=None
    )

    assert page.items[0].blocks is None


async def test_public_download_links_follow_the_mounted_root_without_using_forwarded_host() -> None:
    page = await list_build_schematics.fn(
        7,
        api_request(root_path="/catalogue", forwarded_host="untrusted.example"),
        ConfirmedBuilds(),
        PublicSchematics(),
        page_size=50,
        offset=None,
    )

    assert page.items[0].download_url == "/catalogue/v1/builds/7/schematics/3/content"
    assert "untrusted.example" not in page.items[0].download_url


async def test_public_listing_pages_multiple_attachments_with_offset_anchors() -> None:
    schematics = PublicSchematics(count=3)

    first = await list_build_schematics.fn(
        7,
        api_request(),
        ConfirmedBuilds(),
        schematics,
        page_size=2,
        offset=None,
    )

    assert [item.id for item in first.items] == [3, 4]
    assert first.total == 3
    assert first.next is not None
    assert first.next.offset == 2
    assert first.next.cursor is None
    assert first.prev is None

    last = await list_build_schematics.fn(
        7,
        api_request(),
        ConfirmedBuilds(),
        schematics,
        page_size=2,
        offset=2,
    )

    assert [item.id for item in last.items] == [5]
    assert last.total == 3
    assert last.next is None
    assert last.prev is not None
    assert last.prev.offset == 0
    assert last.prev.cursor is None


@pytest.mark.parametrize("source_format", list(SchematicFormat))
async def test_download_preserves_source_format_and_short_revalidation_cache(source_format: SchematicFormat) -> None:
    schematics = PublicSchematics()
    analysis = schematics.stored.analysis
    schematics.stored = replace(
        schematics.stored,
        analysis=replace(analysis, metrics=replace(analysis.metrics, source_format=source_format)),
    )
    response = await get_schematic_content.fn(
        7,
        3,
        ConfirmedBuilds(),
        schematics,
        ANONYMOUS,
    )

    assert response.content == b"original-schematic"
    assert response.headers["Content-Disposition"].endswith(f'.{source_format.value}"')
    assert response.media_type == "application/octet-stream"
    assert "x-schematic-license" not in response.headers
    assert response.headers["Cache-Control"] == "public, max-age=300, must-revalidate"
    # The standard Link header carries the license instead of a bespoke X- header.
    assert 'rel="license"' in response.headers["Link"]
    assert "creativecommons.org/licenses/by/4.0/" in response.headers["Link"]
    paths = {getattr(route, "path", None) for route in router.routes}
    assert "/schematics/{sha256}/content" not in paths


def test_legacy_record_is_not_public_without_a_distribution_grant() -> None:
    legacy = SchematicPublication()

    assert legacy.is_public_downloadable is False


@pytest.mark.parametrize("source_format", list(SchematicFormat))
async def test_each_stored_format_downloads_under_its_own_extension(source_format: SchematicFormat) -> None:
    """Use the recorded source format for the extension and a server-generated filename stem."""
    schematics = PublicSchematics()
    analysis = schematics.stored.analysis
    schematics.stored = replace(
        schematics.stored,
        analysis=replace(analysis, metrics=replace(analysis.metrics, source_format=source_format)),
    )

    response = await get_schematic_content.fn(
        7,
        3,
        ConfirmedBuilds(),
        schematics,
        ANONYMOUS,
    )

    expected = f'attachment; filename="build-7-schematic-3.{source_format.value}"'
    assert response.headers["Content-Disposition"] == expected
