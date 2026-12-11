"""Receive Discord files for a retained submission draft.

Sources are reserved as required inputs before downloading begins. These reservations
keep failed or unfinished downloads visible to finalization. Registration hands the
bytes to the shared media or schematic intake service; finalization checks their
processing state before admitting the build.
"""

import logging
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse
from uuid import UUID, uuid4, uuid5

import aiohttp
import anyio
import discord

from squid.bot.edit_controller import EditController
from squid.core.errors import ValidationError
from squid.core.submissions.application.attachment_edits import DRAFT_ATTACHMENTS, AttachmentValues, FileMembership
from squid.core.submissions.application.edits import draft_target
from squid.core.submissions.application.intake import classify_supplied_file
from squid.core.submissions.domain.intake import IntakeStatus
from squid.core.submissions.domain.source_files import SubmissionSourceFile
from squid.runtime import BotApplication
from squid_ui.content.text import TextLike
from squid_ui.interactions.forms import UploadedFile

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class DraftUploads:
    draft_id: UUID
    edits: EditController

    async def _stage(
        self, application: BotApplication, files: Sequence[UploadedFile], revision: int
    ) -> tuple[FileMembership, ...]:
        memberships = tuple(
            FileMembership(
                source_id=uuid4(),
                present=True,
                filename=file.name,
                kind=classify_supplied_file(file.name, file.media_type),
            )
            for file in files
        )
        await application.submission_uploads.stage(self.draft_id, revision, memberships)
        return memberships

    async def add(self, files: Sequence[UploadedFile], revision: int, label: TextLike) -> int:
        """Keep failed additions visible and return the number that need attention."""
        application = await self.edits.application()
        memberships = await self._stage(application, files, revision)
        failed = 0
        for item, file in zip(memberships, files, strict=True):
            try:
                await register_uploaded_file(application, self.draft_id, item.source_id, file)
            except Exception:
                await application.submission_intake.fail(self.draft_id, item.source_id)
                failed += 1
        await self.edits.bind(DRAFT_ATTACHMENTS, draft_target(self.draft_id), revision).save(
            AttachmentValues(files=memberships).edit_values(), label
        )
        return failed

    async def replace(self, original: UUID, file: UploadedFile, revision: int, label: TextLike) -> UUID | None:
        """Swap references in one edit once the replacement bytes are registered."""
        application = await self.edits.application()
        (replacement,) = await self._stage(application, (file,), revision)
        try:
            await register_uploaded_file(application, self.draft_id, replacement.source_id, file)
        except Exception:
            return None
        files = (FileMembership(source_id=original, present=False), replacement)
        await self.edits.bind(DRAFT_ATTACHMENTS, draft_target(self.draft_id), revision).save(
            AttachmentValues(files=files).edit_values(), label
        )
        return replacement.source_id


async def receive_attachments(
    application: BotApplication, draft_id: UUID, attachments: Sequence[discord.Attachment]
) -> None:
    """Reserve every source before downloading so an interrupted bundle stays incomplete."""
    for attachment in attachments:
        await application.submission_intake.reserve(
            draft_id,
            uuid5(draft_id, str(attachment.id)),
            attachment.filename,
            attachment.content_type,
        )
    for attachment in attachments:
        await receive_attachment(application, draft_id, uuid5(draft_id, str(attachment.id)), attachment)


async def receive_attachment(
    application: BotApplication, draft_id: UUID, source_id: UUID, attachment: discord.Attachment
) -> None:
    """Receive an already reserved source, skipping it if it is ready.

    Download and registration failures are recorded and logged instead of raised,
    allowing the rest of an attachment bundle to continue. Cancellation propagates.
    """
    retained = await application.submission_intake.get(draft_id, source_id)
    if retained.status is IntakeStatus.READY:
        return
    try:
        await _download_and_register(application, draft_id, source_id, attachment)
    except Exception:
        await application.submission_intake.fail(draft_id, source_id)
        logger.warning("Submission attachment intake failed for source %s", source_id, exc_info=True)


async def _download_and_register(
    application: BotApplication, draft_id: UUID, source_id: UUID, attachment: discord.Attachment
) -> None:
    max_bytes = application.submission_intake.max_file_bytes(attachment.filename, attachment.content_type)
    if attachment.size > max_bytes:
        message = f"This attachment exceeds the upload limit of {max_bytes} bytes."
        raise ValidationError(message)
    with tempfile.TemporaryDirectory(prefix="squid-submission-") as directory:
        path = Path(directory) / "source"
        with anyio.fail_after(60):
            await attachment.save(path)
        if path.stat().st_size > max_bytes:
            message = "Downloaded attachment exceeds the intake limit."
            raise ValidationError(message)
        await application.submission_intake.register_file(draft_id, source_id, path, attachment.content_type)


async def register_uploaded_file(
    application: BotApplication, draft_id: UUID, source_id: UUID, source: UploadedFile
) -> None:
    max_bytes = application.submission_intake.max_file_bytes(source.name, source.media_type)
    if source.size > max_bytes:
        message = f"This file exceeds the upload limit of {max_bytes} bytes."
        raise ValidationError(message)
    with tempfile.TemporaryDirectory(prefix="squid-retry-") as directory:
        path = Path(directory) / "source"
        with anyio.fail_after(60):
            data = await source.read()
        if len(data) > max_bytes:
            message = "Downloaded file exceeds the intake limit."
            raise ValidationError(message)
        await anyio.to_thread.run_sync(path.write_bytes, data)
        await application.submission_intake.register_file(draft_id, source_id, path, source.media_type)


async def receive_retained_file(application: BotApplication, draft_id: UUID, source_id: UUID) -> None:
    """Download a retained Discord source after the user assigns it to a draft.

    Ready and discarded sources need no work. Download failures are recorded and
    re-raised so the caller can offer replacement or discard controls.
    """
    attachment = await application.submission_intake.get(draft_id, source_id)
    if attachment.status in {IntakeStatus.READY, IntakeStatus.DISCARDED}:
        return
    source = attachment.source
    if source is None:
        message = "Upload a replacement for this file."
        raise ValidationError(message)
    await application.submission_intake.reserve(draft_id, source.id, source.filename, source.content_type)
    try:
        await _download_retained_file(application, draft_id, source)
    except Exception:
        await application.submission_intake.fail(draft_id, source.id)
        raise


async def _download_retained_file(application: BotApplication, draft_id: UUID, source: SubmissionSourceFile) -> None:
    url = urlparse(source.url)
    if url.scheme != "https" or url.hostname not in {"cdn.discordapp.com", "media.discordapp.net"}:
        message = "This retained download URL is not a Discord attachment source."
        raise ValidationError(message)
    max_bytes = application.submission_intake.max_file_bytes(source.filename, source.content_type)
    if source.size > max_bytes:
        message = f"This attachment exceeds the upload limit of {max_bytes} bytes."
        raise ValidationError(message)
    with tempfile.TemporaryDirectory(prefix="squid-assignment-") as directory:
        path = Path(directory) / "source"
        with anyio.fail_after(60):
            async with aiohttp.ClientSession() as client, client.get(source.url, allow_redirects=False) as response:
                response.raise_for_status()
                if response.status != 200:
                    message = "Discord did not return the complete attachment."
                    raise ValidationError(message)
                size = 0
                async with await anyio.open_file(path, "wb") as output:
                    async for chunk in response.content.iter_chunked(65536):
                        size += len(chunk)
                        if size > max_bytes:
                            message = "Downloaded source exceeds the intake limit."
                            raise ValidationError(message)
                        await output.write(chunk)
        await application.submission_intake.register_file(draft_id, source.id, path, source.content_type)
