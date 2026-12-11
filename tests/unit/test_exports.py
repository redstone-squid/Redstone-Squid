import csv
import json
from collections.abc import AsyncIterator
from io import StringIO
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest

from squid.core import exports
from squid.core.actors import AnonymousActor
from squid.core.catalogue_exports import CatalogueExports
from squid.core.errors import ValidationError
from squid.core.exports import ExportFormat, ExportTable, encode_export
from squid.core.pagination import Page
from squid.core.records.application import PublicRecordQueryService
from squid.core.records.application.read_models import ALL_RECORDS, PublicRecordSummary, RecordListSort
from squid.core.records.application.standings import RecordStatus
from squid.core.records.domain import BuildKind, RecordCriterion
from tests.support.catalogue import catalogue_name


async def _rows() -> AsyncIterator[dict[str, object]]:
    yield {"title": "=1+1", "label": "", "note": None, "attributes": ["a,b", "雪"]}
    yield {"title": "'literal", "label": "x\ny", "note": '"', "attributes": "text"}


async def test_csv_distinguishes_null_empty_text_and_json() -> None:
    columns = {"title": "string", "label": "string", "note": "string?", "attributes": "json"}
    table = ExportTable("builds", columns, _rows())
    csv_file = await encode_export([table], ExportFormat.CSV)
    with csv_file.file as file:
        first, second = csv.DictReader(StringIO(file.read().decode()), quoting=csv.QUOTE_NOTNULL)
    assert (first["title"], first["label"], first["note"]) == ("'=1+1", "", None)
    assert (second["title"], second["label"], second["note"]) == ("''literal", "x\ny", '"')
    assert json.loads(first["attributes"]) == ["a,b", "雪"]
    assert json.loads(second["attributes"]) == "text"
    data = await encode_export([ExportTable("builds", columns, _rows())], ExportFormat.JSON)
    with data.file as file:
        assert json.load(file)["data"]["builds"] == [row async for row in _rows()]


@pytest.mark.parametrize("format", ExportFormat)
async def test_over_limit_exports_fail(format: ExportFormat, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(exports, "MAX_EXPORT_BYTES", 10)
    with pytest.raises(ValidationError, match="download limit"):
        await encode_export([ExportTable("builds", {"title": "string"}, _rows())], format)


@pytest.mark.parametrize("file_format", ExportFormat)
async def test_populated_record_download(file_format: ExportFormat, monkeypatch: pytest.MonkeyPatch) -> None:
    record = PublicRecordSummary(
        record_id=42,
        catalogue_name=catalogue_name("Smallest door"),
        criterion=RecordCriterion.SMALLEST,
        build_kind=BuildKind.DOOR,
        category_id=17,
        edition="Java",
        release=None,
        status=RecordStatus.RESOLVED,
        holder_build_ids=(),
        holders=(),
    )
    monkeypatch.setattr(PublicRecordQueryService, "list_page", AsyncMock(return_value=Page((record,), 1, None, None)))
    catalogue = CatalogueExports(MagicMock(), Mock(), Mock(), actor=AnonymousActor())

    download = await catalogue.records(file_format, filters=ALL_RECORDS, sort=RecordListSort.ID)
    with download.file as file:
        if file_format is ExportFormat.JSON:
            data = json.load(file)
            (row,) = data["data"]["records"]
            assert data["manifest"]["tables"]["records"]["category_id"] == "integer"
            assert row["category_id"] == 17
        else:
            (row,) = csv.DictReader(StringIO(file.read().decode()))
            assert row["category_id"] == "17"
        assert row["id"] == "42"
