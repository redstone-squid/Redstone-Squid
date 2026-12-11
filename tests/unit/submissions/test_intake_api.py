"""Supplied-file streaming retains failures and resolves replacements in order."""

from pathlib import Path
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from litestar import Request

from squid.api.v1.submission_intake import upload_file
from squid.core.actors import ActingContext, UserActor
from squid.core.errors import NotFoundError, ValidationError
from squid.core.submissions.application.intake import SuppliedAttachment
from squid.core.submissions.domain.intake import IntakeStatus
from squid.runtime import ApiApplication
from tests.support.litestar import make_request


class Intake:
    max_bytes: int = 500 * 1024 * 1024

    def max_file_bytes(self, filename: str, content_type: str | None) -> int:
        return self.max_bytes

    def __init__(self) -> None:
        self.events: list[str] = []
        self.data = b""
        self.source = SuppliedAttachment(uuid4(), "image.png", "image", IntakeStatus.READY)

    async def reserve(self, draft: UUID, source: UUID, filename: str, mime: str | None) -> None:
        self.events.append("reserve")

    async def register_file(self, draft: UUID, source: UUID, path: Path, mime: str | None) -> None:
        self.data = path.read_bytes()
        self.events.append("register")

    async def fail(self, draft: UUID, source: UUID) -> None:
        self.events.append("fail")

    async def list(self, draft: UUID) -> tuple[SuppliedAttachment, ...]:
        return (self.source,)


def request(data: bytes) -> Request:
    async def receive() -> dict[str, object]:
        return {"type": "http.request", "body": data, "more_body": False}

    return make_request(
        {"type": "http", "route_handler": upload_file, "headers": [(b"content-type", b"image/png")]}, receive
    )


async def test_replacement_registers_bytes_before_discarding_original_requirement() -> None:
    intake = Intake()
    uploads, edits = AsyncMock(), AsyncMock()
    application = cast(
        ApiApplication, SimpleNamespace(submission_intake=intake, submission_uploads=uploads, edits=edits)
    )
    result = await upload_file.fn(
        uuid4(),
        uuid4(),
        request(b"source bytes"),
        ActingContext.direct(UserActor(account_id=7)),
        application,
        "image.png",
        replaces=uuid4(),
    )
    uploads.stage_replacement.assert_awaited_once()
    edits.execute.assert_awaited_once_with(uploads.stage_replacement.return_value)
    assert intake.events == ["register"]
    assert intake.data == b"source bytes"
    assert result == [intake.source]


async def test_oversized_upload_is_retained_as_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Intake, "max_bytes", 3)
    intake = Intake()
    with pytest.raises(ValidationError):
        await upload_file.fn(
            uuid4(),
            uuid4(),
            request(b"too large"),
            ActingContext.direct(UserActor(account_id=7)),
            cast(ApiApplication, SimpleNamespace(submission_intake=intake)),
            "image.png",
        )
    assert intake.events == ["reserve", "fail"]
    assert intake.data == b""


async def test_missing_original_fails_before_uploading_new_bytes() -> None:
    intake, uploads, edits = Intake(), AsyncMock(), AsyncMock()
    uploads.stage_replacement.side_effect = NotFoundError
    application = cast(
        ApiApplication, SimpleNamespace(submission_intake=intake, submission_uploads=uploads, edits=edits)
    )
    with pytest.raises(NotFoundError):
        await upload_file.fn(
            uuid4(),
            uuid4(),
            request(b"new"),
            ActingContext.direct(UserActor(account_id=7)),
            application,
            "new.png",
            replaces=uuid4(),
        )
    assert intake.events == []
    edits.execute.assert_not_awaited()
