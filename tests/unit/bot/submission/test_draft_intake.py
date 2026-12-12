"""Reserve every supplied attachment before downloading any of them.

A failed download remains a draft requirement, so finalization cannot silently omit that file.
"""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from types import SimpleNamespace
from typing import cast, override
from uuid import UUID, uuid4

import aiohttp
import discord
import pytest
import wrapture

from squid.bot.submission.draft_intake import receive_attachments, receive_retained_file
from squid.core.errors import ValidationError
from squid.core.media.application.jobs import MediaProcessingJobService
from squid.core.media.domain import MediaLimits
from squid.core.schematics.domain.models import SCHEMATIC_FILE_SCHEMA_MAX_BYTES
from squid.core.submissions.application.intake import SubmissionAttachmentIntake, SuppliedAttachment
from squid.core.submissions.application.schematics import DraftSchematicService
from squid.core.submissions.domain.intake import IntakeStatus
from squid.core.submissions.domain.source_files import SubmissionSourceFile
from tests.support.services import bot_application


class Intake(SubmissionAttachmentIntake):
    def __init__(self, *, media_limits: MediaLimits | None = None) -> None:
        self._schematics = cast(DraftSchematicService, SimpleNamespace(max_bytes=SCHEMATIC_FILE_SCHEMA_MAX_BYTES))
        self._media = cast(MediaProcessingJobService, SimpleNamespace(limits=media_limits or MediaLimits()))
        self.files: dict[UUID, SuppliedAttachment] = {}
        self.registered: list[bytes] = []

    @override
    async def reserve(
        self, draft_id: UUID, source_id: UUID, filename: str, content_type: str | None
    ) -> SuppliedAttachment:
        self.files[source_id] = SuppliedAttachment(source_id, filename, "image", IntakeStatus.PENDING)
        return self.files[source_id]

    @override
    async def get(self, draft_id: UUID, source_id: UUID) -> SuppliedAttachment:
        return self.files[source_id]

    @override
    async def register_file(self, draft_id: UUID, source_id: UUID, path: Path, content_type: str | None) -> None:
        self.registered.append(path.read_bytes())
        self.files[source_id] = replace(self.files[source_id], status=IntakeStatus.READY)

    @override
    async def fail(self, draft_id: UUID, source_id: UUID) -> None:
        self.files[source_id] = replace(self.files[source_id], status=IntakeStatus.FAILED)


@dataclass
class Attachment:
    id: int
    intake: Intake
    fails: bool = False
    filename: str = "image.png"
    content_type: str = "image/png"
    size: int = 4
    data: bytes = b"file"
    expected_reservations: int = 1

    @property
    def url(self) -> str:
        return f"https://cdn.discordapp.com/{self.id}"


def install_download(monkeypatch: pytest.MonkeyPatch, attachments: list[Attachment]) -> None:
    def get(_client: aiohttp.ClientSession, url: str, **_kwargs: object) -> object:
        item = next(attachment for attachment in attachments if attachment.url == url)
        assert len(item.intake.files) == item.expected_reservations
        if item.fails:
            raise OSError("download interrupted")
        return cdn_response(item.data)

    monkeypatch.setattr(aiohttp.ClientSession, "get", get)


async def test_reserves_all_files_before_download_and_retains_partial_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    intake = Intake()
    application = bot_application(submission_intake=intake)
    attachments = [
        Attachment(1, intake, fails=True, expected_reservations=2),
        Attachment(2, intake, expected_reservations=2),
    ]
    install_download(monkeypatch, attachments)
    await receive_attachments(application, uuid4(), cast(list[discord.Attachment], attachments))
    assert [item.status for item in intake.files.values()] == [IntakeStatus.FAILED, IntakeStatus.READY]
    assert intake.registered == [b"file"]


@dataclass(frozen=True)
class CDNResponse:
    chunks: tuple[bytes, ...]
    status: int = 200

    def raise_for_status(self) -> None:
        pass

    @property
    def content(self) -> CDNResponse:
        return self

    async def iter_chunked(self, _size: int) -> AsyncGenerator[bytes]:
        for chunk in self.chunks:
            yield chunk


@asynccontextmanager
async def cdn_response(*chunks: bytes, status: int = 200) -> AsyncGenerator[CDNResponse]:
    yield CDNResponse(chunks, status)


@pytest.mark.parametrize("status", [IntakeStatus.READY, IntakeStatus.DISCARDED])
async def test_terminal_attachment_retry_needs_no_download_source(status: IntakeStatus) -> None:
    intake = Intake()
    source_id = uuid4()
    attachment = SuppliedAttachment(source_id, "clip.mp4", "video", status)
    intake.files[source_id] = attachment

    await receive_retained_file(bot_application(submission_intake=intake), uuid4(), source_id)

    assert intake.files[source_id] == attachment
    assert intake.registered == []


@pytest.mark.parametrize("status", [206, 302])
async def test_retry_rejects_partial_or_redirected_downloads(status: int) -> None:
    intake = Intake()
    source = SubmissionSourceFile(uuid4(), "clip.mp4", "video/mp4", "https://cdn.discordapp.com/clip.mp4", 4)
    intake.files[source.id] = SuppliedAttachment(source.id, source.filename, "video", IntakeStatus.PENDING, source)
    get = wrapture.binding(aiohttp.ClientSession, "get").on_call.returns(cdn_response(b"data", status=status))
    with wrapture.timeline(get), pytest.raises(ValidationError, match="complete attachment"):
        await receive_retained_file(bot_application(submission_intake=intake), uuid4(), source.id)
    assert intake.files[source.id].status is IntakeStatus.FAILED
    assert intake.registered == []
