"""Transport and association acceptance tests for submission media routes."""

import asyncio
import os
import threading
from collections.abc import Sequence
from pathlib import Path
from uuid import uuid4

import anyio
import pytest
from httpx import AsyncClient
from litestar import Request
from litestar.exceptions import InternalServerException
from litestar.types import ReceiveMessage

from squid.api.v1 import submission_media
from squid.api.v1.submission_media import upload_draft_media
from squid.core.actors import ActingContext, UserActor, current_acting_context
from squid.core.media.domain import MediaKind
from squid.core.submissions.application import DraftAttachmentService
from tests.support.litestar import asgi_transport, make_request
from tests.unit.submissions.media_api_fakes import (
    ACCOUNT_ID,
    DRAFT_ID,
    OTHER_UPLOAD_ID,
    UPLOAD_ID,
    FakeDrafts,
    FakeMedia,
    app_with_fakes,
    snapshot,
)

pytestmark = pytest.mark.asyncio


def raw_request(
    headers: list[tuple[bytes, bytes]],
    *,
    query_string: bytes = b"",
    messages: Sequence[ReceiveMessage] = (),
) -> Request:
    """Supply exact ASGI headers and receive messages without HTTP-client normalization."""
    scope = {
        "type": "http",
        "route_handler": upload_draft_media,
        "http_version": "1.1",
        "method": "POST",
        "scheme": "https",
        "path": "/media",
        "raw_path": b"/media",
        "query_string": query_string,
        "headers": headers,
        "client": ("127.0.0.1", 1234),
        "server": ("test", 443),
    }
    pending = iter(messages)

    async def receive() -> ReceiveMessage:
        return next(pending)

    return make_request(scope, receive)


async def upload_image(request: Request, media: FakeMedia | None = None) -> None:
    media = media or FakeMedia([])
    context = ActingContext.direct(UserActor(account_id=ACCOUNT_ID))
    with current_acting_context.set(context):
        await upload_draft_media.fn(
            draft_id=DRAFT_ID,
            kind=MediaKind.IMAGE,
            request=request,
            attachments=DraftAttachmentService(FakeDrafts(media.events), media),
            context=context,
            upload_id=UPLOAD_ID,
        )


@pytest.fixture
def staging_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(submission_media.tempfile, "tempdir", str(tmp_path))
    return tmp_path


async def test_upload_streams_to_private_file_and_returns_only_safe_state() -> None:
    events: list[str] = []
    media = FakeMedia(events)
    app = app_with_fakes(media, FakeDrafts(events))

    async with AsyncClient(transport=asgi_transport(app), base_url="http://test") as client:
        response = await client.post(
            f"/submissions/drafts/{DRAFT_ID}/media/video",
            params={"upload_id": str(UPLOAD_ID)},
            headers={"Content-Type": "Video/MP4", "Content-Length": "4"},
            content=b"abcd",
        )

    assert response.status_code == 202
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["Squid-Max-Upload-Bytes"] == "8"
    assert response.json() == {
        "id": str(UPLOAD_ID),
        "draft_id": str(DRAFT_ID),
        "kind": "video",
        "status": "processing",
        "source_content_type": "video/mp4",
        "artifacts": [],
    }
    assert events == ["owner", "owner", "submit"]
    assert media.staged_bytes == b"abcd"
    if os.name == "posix":
        assert media.staged_mode == 0o600
        assert media.parent_mode == 0o700
    assert media.submission is not None
    assert media.staged_path is not None
    assert not media.staged_path.exists()
    assert media.staged_parent is not None
    assert not media.staged_parent.exists()


async def test_unbounded_content_length_returns_structured_limit_error_without_integer_conversion() -> None:
    events: list[str] = []
    app = app_with_fakes(FakeMedia(events), FakeDrafts(events))

    async with AsyncClient(transport=asgi_transport(app), base_url="http://test") as client:
        response = await client.post(
            f"/submissions/drafts/{DRAFT_ID}/media/image",
            headers={"Content-Type": "image/png", "Content-Length": "9" * 4301},
            content=b"x",
        )

    assert response.status_code == 400
    assert response.json()["context"] == {
        "fields": [],
        "reason": "limit_exceeded",
        "violations": [{"measure": "source_bytes", "limit": 8}],
    }
    assert events == ["owner"]


async def test_upload_checks_draft_ownership_before_inspecting_or_staging_body() -> None:
    events: list[str] = []
    media = FakeMedia(events)
    app = app_with_fakes(media, FakeDrafts(events, deny=True))

    async with AsyncClient(transport=asgi_transport(app), base_url="http://test") as client:
        response = await client.post(
            f"/submissions/drafts/{DRAFT_ID}/media/video",
            headers={"Content-Type": "not a media type", "Content-Length": "4"},
            content=b"four",
        )

    assert response.status_code == 403
    assert events == ["owner"]
    assert media.submission is None


@pytest.mark.parametrize(
    "failure",
    [
        pytest.param(RuntimeError("storage failed"), id="error"),
        pytest.param(asyncio.CancelledError(), id="cancellation"),
    ],
)
async def test_upload_cleans_private_stage_when_registration_aborts(failure: BaseException) -> None:
    events: list[str] = []
    media = FakeMedia(events, failure=failure)
    request = raw_request(
        [(b"content-type", b"image/png"), (b"content-length", b"4")],
        messages=(
            {"type": "http.request", "body": b"ab", "more_body": True},
            {"type": "http.request", "body": b"cd", "more_body": False},
        ),
    )

    with pytest.raises(type(failure)):
        await upload_image(request, media)

    assert media.staged_path is not None
    assert not media.staged_path.exists()
    assert media.staged_parent is not None
    assert not media.staged_parent.exists()


async def test_upload_disconnect_closes_and_removes_partial_stage(staging_root: Path) -> None:
    request = raw_request(
        [(b"content-type", b"image/png"), (b"content-length", b"4")],
        messages=(
            {"type": "http.request", "body": b"ab", "more_body": True},
            {"type": "http.disconnect"},
        ),
    )

    with pytest.raises(InternalServerException, match="client disconnected"):
        await upload_image(request)

    assert list(staging_root.iterdir()) == []


async def test_cancellation_waits_for_blocking_write_before_closing_and_removing_stage(
    staging_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started = threading.Event()
    release = threading.Event()
    real_write_all = submission_media._write_all

    # Hold the worker thread inside the write so cancellation cannot safely close its descriptor yet.
    def blocking_write(descriptor: int, data: bytes) -> None:
        started.set()
        if not release.wait(timeout=5):
            msg = "test did not release the blocking write"
            raise TimeoutError(msg)
        real_write_all(descriptor, data)

    monkeypatch.setattr(submission_media, "_write_all", blocking_write)
    request = raw_request(
        [(b"content-type", b"image/png"), (b"content-length", b"4")],
        messages=({"type": "http.request", "body": b"data", "more_body": False},),
    )
    cancel_scope = anyio.CancelScope()
    settled = anyio.Event()

    async def upload() -> None:
        try:
            with cancel_scope:
                await upload_image(request)
        finally:
            settled.set()

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(upload)
        with anyio.fail_after(2):
            while not started.is_set():
                await anyio.sleep(0)

        try:
            cancel_scope.cancel()
            await anyio.sleep(0)
            (directory,) = staging_root.iterdir()
            assert (directory / "source").is_file()
            assert not settled.is_set()
        finally:
            release.set()
        with anyio.fail_after(2):
            await settled.wait()

    assert list(staging_root.iterdir()) == []


async def test_cross_draft_lookup_and_missing_discard_are_not_visible() -> None:
    events: list[str] = []
    media = FakeMedia(events)
    media.snapshots[UPLOAD_ID] = snapshot(draft_id=uuid4())
    app = app_with_fakes(media, FakeDrafts(events))

    async with AsyncClient(transport=asgi_transport(app), base_url="http://test") as client:
        get_response = await client.get(f"/submissions/drafts/{DRAFT_ID}/media/{UPLOAD_ID}")
        delete_response = await client.delete(
            f"/submissions/drafts/{DRAFT_ID}/media/{OTHER_UPLOAD_ID}", headers={"If-Match": f'"draft-{DRAFT_ID}-r0"'}
        )

    assert get_response.status_code == 404
    assert delete_response.status_code == 404
