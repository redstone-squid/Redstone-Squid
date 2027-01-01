"""Import a retained-files manifest into private attachment storage."""

import argparse
import asyncio
import json
import mimetypes
from functools import partial
from pathlib import Path
from uuid import UUID

from sqlalchemy import update

import squid.core.persistence.model_registry  # noqa: F401
from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.config import load_worker_process_config
from squid.core.actors import ActingContext
from squid.core.artifacts.infrastructure import create_artifact_store
from squid.core.attachments.models import Attachment
from squid.core.attachments.service import AttachmentService, Original
from squid.core.media.models import MediaUploadRecord
from squid.core.persistence.engine import DatabaseEngine


async def run(root: Path, command: str) -> None:
    config = load_worker_process_config()
    database = DatabaseEngine(config.database)
    store = create_artifact_store(config.storage)
    factory = partial(SqlAlchemyUnitOfWork, database.async_session, ActingContext.worker("attachment-import"))
    attachments = AttachmentService(factory, store)
    seen: set[UUID] = set()
    created = total = 0
    try:
        with (root / "retained-files.jsonl").open() as manifest:
            for line in manifest:
                entry = json.loads(line)
                if not entry["retained"]:
                    continue
                original = Original(
                    id=UUID(entry["source_id"]),
                    filename=entry["filename"],
                    content_type=mimetypes.guess_file_type(entry["filename"])[0] or "application/octet-stream",
                    byte_size=entry["byte_size"],
                    sha256=entry["sha256"],
                    source_message_id=entry["source_message_id"],
                    source_attachment_id=entry["attachment_id"],
                )
                if original.id in seen:
                    msg = f"Duplicate original {original.id}"
                    raise ValueError(msg)
                seen.add(original.id)
                total += original.byte_size
                path = root / "retained-files" / str(original.id)
                if command == "import":
                    created += await attachments.retain(original, path)
                elif command == "verify":
                    await attachments.verify(original)
                else:
                    await asyncio.to_thread(original.check_source, path)
        if not seen:
            msg = "No retained originals in manifest"
            raise ValueError(msg)
        if command == "import":
            async with database.async_session.begin() as session:
                # The historical pipeline sometimes replaced an input before processing.
                linked = await session.scalars(
                    update(MediaUploadRecord)
                    .where(
                        MediaUploadRecord.attachment_id.is_(None),
                        MediaUploadRecord.id.in_(seen),
                        MediaUploadRecord.id == Attachment.id,
                        MediaUploadRecord.source_sha256 == Attachment.sha256,
                    )
                    .values(attachment_id=Attachment.id)
                    .returning(MediaUploadRecord.id)
                    .execution_options(synchronize_session=False)
                )
                print(f"Linked {len(linked.all())} media uploads.")
        print(f"{command}: checked {len(seen)} originals ({total} bytes), created {created}.")
    finally:
        await store.aclose()
        await database.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("check", "import", "verify"))
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    asyncio.run(run(args.root, args.command))
