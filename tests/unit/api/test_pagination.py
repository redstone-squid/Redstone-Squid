"""REST pagination parameters: what they accept, refuse, and serialize to."""

import pytest
from litestar import Litestar
from litestar.testing import TestClient

from squid.api.pagination import resolve_selector
from squid.core.errors import ErrorCode, ValidationError
from squid.core.pagination import PageCursor
from tests.unit.api.fakes import MockDatabaseManager


def test_a_request_may_address_its_page_only_one_way() -> None:
    with pytest.raises(ValidationError) as error:
        resolve_selector(offset=20, cursor=PageCursor("id", 9, 9).encode())

    assert error.value.code is ErrorCode.INVALID_QUERY


def test_a_malformed_cursor_asks_the_client_to_start_over() -> None:
    with pytest.raises(ValidationError) as error:
        resolve_selector(offset=None, cursor="garbage")

    assert error.value.code is ErrorCode.INVALID_PAGE_CURSOR


def test_public_list_revalidates_its_representation(app_factory: tuple[Litestar, MockDatabaseManager]) -> None:
    app, _database = app_factory
    with TestClient(app) as client:
        first = client.get("/v1/builds")
        assert first.status_code == 200
        etag = first.headers["ETag"]
        cached = client.get("/v1/builds", headers={"If-None-Match": f"W/{etag}"})
        assert (cached.status_code, cached.content, cached.headers["ETag"]) == (304, b"", etag)
        assert client.get("/v1/builds", headers={"If-None-Match": '"old"'}).status_code == 200
