"""Local and S3-compatible artifact storage adapters."""

import asyncio
import errno
import hashlib
import os
import stat
import tempfile
from collections.abc import Generator
from contextlib import closing, contextmanager
from io import BytesIO, Reader, Writer
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO

lazy import boto3.session
lazy from botocore.config import Config
lazy from botocore.exceptions import ClientError

from squid.config import ObjectStorageConfig
from squid.core.artifacts.application import ArtifactMetadata
from squid.core.errors import DataIntegrityError, InvalidStateError, ValidationError
from squid.core.i18n import tr


class ArtifactTooLargeError(ValidationError):
    """An upload or download exceeded the caller's byte limit."""


class ArtifactSourceChangedError(DataIntegrityError):
    """A staged source changed while it was being copied to durable storage."""


class LocalArtifactStore:
    """Store artifacts in a local directory, replacing files atomically.

    Content types are ignored. Writes return a digest, but stat reads only the
    file size and does not hash the stored file.
    """

    def __init__(self, directory: Path, *, prefix: str = "") -> None:
        self._directory = directory
        self._prefix = prefix.strip("/")

    async def put(self, key: str, data: bytes, *, content_type: str) -> ArtifactMetadata:
        del content_type
        return await asyncio.to_thread(self._write_atomic, self._path(key), data)

    async def put_path(
        self,
        key: str,
        source: Path,
        *,
        content_type: str,
        max_bytes: int,
    ) -> ArtifactMetadata:
        """Copy a regular staged file without loading it into application memory."""
        del content_type
        return await asyncio.to_thread(_copy_regular_atomic, source, self._path(key), max_bytes)

    async def get(self, key: str, *, max_bytes: int) -> bytes | None:
        _require_positive_budget(max_bytes)
        path = self._path(key)
        try:
            return await asyncio.to_thread(self._read_bounded, path, max_bytes)
        except FileNotFoundError:
            return None

    async def get_path(
        self,
        key: str,
        destination: Path,
        *,
        max_bytes: int,
    ) -> ArtifactMetadata | None:
        """Copy a stored object to a caller-owned path with a hard byte bound."""
        try:
            return await asyncio.to_thread(_copy_regular_atomic, self._path(key), destination, max_bytes)
        except FileNotFoundError:
            return None

    async def stat(self, key: str) -> ArtifactMetadata | None:
        path = self._path(key)
        try:
            byte_size = (await asyncio.to_thread(path.stat)).st_size
        except FileNotFoundError:
            return None
        return ArtifactMetadata(byte_size=byte_size)

    async def delete(self, key: str) -> None:
        path = self._path(key)
        try:
            await asyncio.to_thread(path.unlink)
        except FileNotFoundError:
            return

    async def aclose(self) -> None:
        """Do nothing; this adapter keeps no files or connections open between calls."""

    def _path(self, key: str) -> Path:
        normalized = _relative_key(key)
        return self._directory.joinpath(self._prefix, *normalized.parts)

    @staticmethod
    def _write_atomic(path: Path, data: bytes) -> ArtifactMetadata:
        with _stage_copy(BytesIO(data), path, len(data)) as metadata:
            return metadata

    @staticmethod
    def _read_bounded(path: Path, max_bytes: int) -> bytes:
        with path.open("rb") as stream:
            data = stream.read(max_bytes + 1)
        if len(data) > max_bytes:
            msg = f"Artifact exceeds the {max_bytes}-byte download budget."
            raise ArtifactTooLargeError(msg)
        return data


class S3ArtifactStore:
    """S3-compatible adapter with explicit timeouts and bounded downloads."""

    def __init__(self, config: ObjectStorageConfig) -> None:
        if config.backend != "s3" or config.bucket is None:
            raise InvalidStateError(
                tr(
                    t"artifacts-artifactstore-requires-object = S3ArtifactStore "
                    t"requires an S3 object-storage configuration."
                )
            )
        session = boto3.session.Session(
            aws_access_key_id=config.access_key.get_secret_value() if config.access_key is not None else None,
            aws_secret_access_key=(config.secret_key.get_secret_value() if config.secret_key is not None else None),
            region_name=config.region,
        )
        self._client: Any = session.client(
            "s3",
            endpoint_url=str(config.endpoint) if config.endpoint is not None else None,
            config=Config(
                connect_timeout=config.connect_timeout_seconds,
                read_timeout=config.read_timeout_seconds,
                retries={"max_attempts": config.max_attempts, "mode": "standard"},
                s3={"addressing_style": config.addressing_style},
            ),
        )
        self._bucket = config.bucket
        self._prefix = config.prefix.strip("/")

    async def put(self, key: str, data: bytes, *, content_type: str) -> ArtifactMetadata:
        digest = hashlib.sha256(data).hexdigest()
        await asyncio.to_thread(
            self._client.put_object,
            Bucket=self._bucket,
            Key=self._key(key),
            Body=data,
            ContentLength=len(data),
            ContentType=content_type,
            Metadata={"sha256": digest},
        )
        return ArtifactMetadata(byte_size=len(data), sha256=digest)

    async def put_path(
        self,
        key: str,
        source: Path,
        *,
        content_type: str,
        max_bytes: int,
    ) -> ArtifactMetadata:
        """Upload a bounded regular staged file through the SDK's streaming body."""
        return await asyncio.to_thread(
            self._put_path,
            self._key(key),
            source,
            content_type,
            max_bytes,
        )

    async def get(self, key: str, *, max_bytes: int) -> bytes | None:
        _require_positive_budget(max_bytes)
        return await asyncio.to_thread(self._get, self._key(key), max_bytes)

    def _get(self, key: str, max_bytes: int) -> bytes | None:
        with self._download(key, max_bytes) as download:
            if download is None:
                return None
            body, byte_size = download
            data = body.read(max_bytes + 1)
        if len(data) > max_bytes:
            msg = f"Artifact exceeds the {max_bytes}-byte download budget."
            raise ArtifactTooLargeError(msg)
        _require_download_size(len(data), byte_size)
        return bytes(data)

    async def get_path(
        self,
        key: str,
        destination: Path,
        *,
        max_bytes: int,
    ) -> ArtifactMetadata | None:
        """Stream a bounded object into a caller-owned path."""
        return await asyncio.to_thread(self._get_path, self._key(key), destination, max_bytes)

    async def stat(self, key: str) -> ArtifactMetadata | None:
        try:
            response = await asyncio.to_thread(self._client.head_object, Bucket=self._bucket, Key=self._key(key))
        except ClientError as error:
            if _is_not_found(error):
                return None
            raise
        metadata = response.get("Metadata", {})
        return ArtifactMetadata(byte_size=int(response["ContentLength"]), sha256=metadata.get("sha256"))

    async def delete(self, key: str) -> None:
        await asyncio.to_thread(self._client.delete_object, Bucket=self._bucket, Key=self._key(key))

    async def aclose(self) -> None:
        """Close the SDK connection pool."""
        await asyncio.to_thread(self._client.close)

    def _key(self, key: str) -> str:
        normalized = _relative_key(key)
        relative = normalized.as_posix()
        return f"{self._prefix}/{relative}" if self._prefix else relative

    def _put_path(self, key: str, source: Path, content_type: str, max_bytes: int) -> ArtifactMetadata:
        with _regular_source(source, max_bytes) as (stream, initial):
            _, digest = _hash_stream(stream, max_bytes)
            stream.seek(0)
            self._client.put_object(
                Bucket=self._bucket,
                Key=key,
                Body=stream,
                ContentLength=initial.st_size,
                ContentType=content_type,
                Metadata={"sha256": digest},
            )
            # The object is already uploaded. Remove it if the source changed,
            # because its stored digest may describe different bytes.
            try:
                _require_unchanged(stream.fileno(), initial)
            except ArtifactSourceChangedError:
                self._client.delete_object(Bucket=self._bucket, Key=key)
                raise
        return ArtifactMetadata(byte_size=initial.st_size, sha256=digest)

    def _get_path(self, key: str, destination: Path, max_bytes: int) -> ArtifactMetadata | None:
        _require_positive_budget(max_bytes)
        with self._download(key, max_bytes) as download:
            if download is None:
                return None
            body, byte_size = download
            with _stage_copy(body, destination, max_bytes) as metadata:
                _require_download_size(metadata.byte_size, byte_size)
                return metadata

    @contextmanager
    def _download(self, key: str, max_bytes: int) -> Generator[tuple[Reader[bytes], int] | None]:
        # Keep acquisition, reading, and closing in one thread even if the caller is cancelled.
        try:
            response = self._client.get_object(Bucket=self._bucket, Key=key)
        except ClientError as error:
            if _is_not_found(error):
                yield None
                return
            raise
        with closing(response["Body"]) as body:
            byte_size = int(response.get("ContentLength", 0))
            if byte_size > max_bytes:
                msg = f"Artifact exceeds the {max_bytes}-byte download budget."
                raise ArtifactTooLargeError(msg)
            yield body, byte_size


def _relative_key(key: str) -> PurePosixPath:
    normalized = PurePosixPath(key)
    if normalized.is_absolute() or not normalized.parts or any(part in {"", ".", ".."} for part in normalized.parts):
        raise ValidationError(
            tr(t"artifacts-artifact-keys-non = Artifact keys must be non-empty relative paths without traversal.")
        )
    return normalized


def create_artifact_store(config: ObjectStorageConfig) -> LocalArtifactStore | S3ArtifactStore:
    """Build the configured process-owned artifact adapter."""
    if config.backend == "s3":
        return S3ArtifactStore(config)
    return LocalArtifactStore(config.local_directory, prefix=config.prefix)


def _is_not_found(error: ClientError) -> bool:
    code = error.response.get("Error", {}).get("Code", "")
    return code in {"404", "NoSuchKey", "NotFound"}


def _copy_regular_atomic(source: Path, destination: Path, max_bytes: int) -> ArtifactMetadata:
    """Copy and hash a file, replacing the destination only after validation succeeds."""
    with (
        _regular_source(source, max_bytes) as (stream, initial),
        _stage_copy(stream, destination, max_bytes) as metadata,
    ):
        _require_unchanged(stream.fileno(), initial)
        return metadata


@contextmanager
def _regular_source(path: Path, max_bytes: int) -> Generator[tuple[BinaryIO, os.stat_result]]:
    """Reject symlinks at the final path component where O_NOFOLLOW is available."""
    _require_positive_budget(max_bytes)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError as error:
        if error.errno != errno.ELOOP:
            raise
        raise ValidationError(
            tr(t"artifacts-artifact-sources-regular = Artifact sources must be regular files.")
        ) from error
    try:
        initial = os.fstat(descriptor)
        if not stat.S_ISREG(initial.st_mode):
            raise ValidationError(tr(t"artifacts-artifact-sources-regular = Artifact sources must be regular files."))
        if initial.st_size > max_bytes:
            msg = f"Artifact exceeds the {max_bytes}-byte transfer budget."
            raise ArtifactTooLargeError(msg)
        with os.fdopen(descriptor, "rb", closefd=False) as stream:
            yield stream, initial
    finally:
        os.close(descriptor)


def _hash_stream(stream: Reader[bytes], max_bytes: int, output: Writer[bytes] | None = None) -> tuple[int, str]:
    digest = hashlib.sha256()
    consumed = 0
    while chunk := stream.read(min(1024 * 1024, max_bytes - consumed + 1)):
        consumed += len(chunk)
        if consumed > max_bytes:
            msg = f"Artifact exceeds the {max_bytes}-byte transfer budget."
            raise ArtifactTooLargeError(msg)
        digest.update(chunk)
        if output is not None:
            output.write(chunk)
    return consumed, digest.hexdigest()


def _require_unchanged(descriptor: int, initial: os.stat_result) -> None:
    """Reject changes to file identity, size, or modification time since opening.

    This is a metadata check, not a lock. Callers must keep staged files unchanged
    throughout a transfer; rewriting bytes while preserving metadata can evade it.
    """
    current = os.fstat(descriptor)
    if (
        current.st_dev,
        current.st_ino,
        current.st_size,
        current.st_mtime_ns,
    ) != (
        initial.st_dev,
        initial.st_ino,
        initial.st_size,
        initial.st_mtime_ns,
    ):
        msg = "Artifact source changed while it was being transferred."
        raise ArtifactSourceChangedError(msg)


@contextmanager
def _stage_copy(source: Reader[bytes], destination: Path, max_bytes: int) -> Generator[ArtifactMetadata]:
    """Replace the destination only after the caller validates the completed copy."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{destination.name}.", dir=destination.parent)
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as output:
            size, digest = _hash_stream(source, max_bytes, output)
            output.flush()
            os.fsync(output.fileno())
        yield ArtifactMetadata(byte_size=size, sha256=digest)
        temporary_path.replace(destination)
    finally:
        temporary_path.unlink(missing_ok=True)


def _require_download_size(actual: int, expected: int) -> None:
    if actual != expected:
        msg = "Artifact download did not match its declared byte size."
        raise ArtifactSourceChangedError(msg)


def _require_positive_budget(max_bytes: int) -> None:
    if max_bytes < 1:
        raise InvalidStateError(
            tr(t"artifacts-artifact-transfer-budgets = Artifact transfer budgets must be positive.")
        )
