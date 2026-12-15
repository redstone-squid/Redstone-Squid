"""Public catalogue API contract extensions."""

from datetime import datetime
from typing import Any, cast, override

import pytest
from litestar import Litestar, Request
from litestar.types import Scope

from squid.api.security import ANONYMOUS
from squid.api.v1.records import get_record
from squid.api.v1.schemas.builds import BuildDetail
from squid.core.builds.application import PublicBuildSummary
from squid.core.builds.domain import BuildStatus, MediaTypeLiteral
from squid.core.builds.models import Build, Door
from squid.core.records.application import PublicRecordQueryService
from squid.core.records.application.read_models import PublicRecordDetail
from squid.core.records.application.results import RecordHolder, RecordOutcome, TitleResult
from squid.core.records.domain import RecordCriterion
from squid.core.records.domain.build_records import BuildRecords
from squid.core.records.domain.categories import CategoryIdentity, DoorShape
from tests.support.catalogue import catalogue_name
from tests.support.tags import assign_tags, official_tag
from tests.unit.api.fakes import build_application


def catalogue_build(build_id: int, **changes: Any) -> Build:
    values: dict[str, Any] = {
        "id": build_id,
        "submitter_account_id": 123,
        "submission_status": BuildStatus.APPROVED,
        "versions": ["Java 1.21.5"],
        "version_spec": ">=1.21",
        "width": 3,
        "height": 4,
        "depth": 5,
        "door_width": 2,
        "door_height": 3,
        "patterns": ["Regular"],
        "orientation": "Door",
        "normal_opening_time": 8,
        "normal_closing_time": 10,
    }
    url_fields = {name: changes.pop(name) for name in ("image_urls", "video_urls", "render_urls") if name in changes}
    values.update(changes)
    build = Door(**values)
    media_types: dict[str, MediaTypeLiteral] = {
        "image_urls": "image",
        "video_urls": "video",
        "render_urls": "render",
    }
    for name, urls in url_fields.items():
        build.replace_links(media_types[name], urls)
    return build


def published_record(*holder_build_ids: int) -> TitleResult:
    return TitleResult(
        2222,
        None,
        1,
        CategoryIdentity(DoorShape("2x3", "Door")),
        RecordCriterion.FASTEST,
        RecordOutcome(tuple(RecordHolder(id_, {}) for id_ in holder_build_ids)),
        catalogue_name=catalogue_name("Fastest 2x3 door", "All versions"),
    )


class PublicRecordFake(PublicRecordQueryService):
    def __init__(self, record: TitleResult, builds: list[Build]) -> None:
        self.record = record
        self.builds = tuple(PublicBuildSummary.from_build(build) for build in builds)
        self.requests: list[int] = []

    @override
    async def get(
        self,
        record_id: int,
        *,
        version: str = "all_time",
        at: datetime | None = None,
        as_published_at: datetime | None = None,
    ) -> PublicRecordDetail | None:
        self.requests.append(record_id)
        if record_id != self.record.title_id:
            return None
        return PublicRecordDetail.from_result(self.record, {build.id: build for build in self.builds})


def test_public_build_shows_only_its_most_specific_restriction() -> None:
    build = catalogue_build(42)
    assign_tags(build, *(official_tag(name, "wiring-placement") for name in ("Full Seamless", "Quart Seamless")))
    detail = BuildDetail.from_domain(build, BuildRecords())
    listing = PublicBuildSummary.from_build(build, include_broader_tags=True)
    assert [tag.name for tag in listing.tags] == ["Full Seamless", "Quart Seamless"]
    assert [tag.name for tag in detail.tags] == ["Full Seamless"]
    assert detail.restrictions["wiring_placement_restrictions"] == ["Full Seamless"]
    assert "Full Seamless" in detail.catalogue_name.inline
    assert "Quart Seamless" not in detail.catalogue_name.inline


@pytest.mark.asyncio
async def test_record_detail_hydrates_holders_in_record_order() -> None:
    record = published_record(41, 42)
    records = PublicRecordFake(record, [catalogue_build(41), catalogue_build(42)])

    request = Request(cast(Scope, {"type": "http", "litestar_app": Litestar([]), "headers": []}))
    detail = await get_record.fn(request, record.title_id, records, build_application(), ANONYMOUS)

    assert detail.holder_build_ids == (41, 42)
    assert [build.id for build in detail.holder_builds] == [41, 42]
    assert records.requests == [record.title_id]
