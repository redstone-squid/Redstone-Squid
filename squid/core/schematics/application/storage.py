"""Schematic file storage with application-owned metadata transactions."""

import hashlib
from typing import Protocol

from squid.core.actors import Actor
from squid.core.artifacts import ArtifactStore
from squid.core.builds.application.ports import BuildEditingUnitOfWork
from squid.core.errors import DataIntegrityError
from squid.core.schematics.application.attachments import OutdatedSchematic, SchematicPublication, StoredSchematic
from squid.core.schematics.application.duplicates import ALL_BUILDS, DuplicateScope
from squid.core.schematics.domain.doors.detection import DoorCycle
from squid.core.schematics.domain.flight import Launch
from squid.core.schematics.domain.models import (
    FingerprintPreset,
    SchematicAnalysis,
    SchematicFormat,
    SchematicMetrics,
)
from squid.core.schematics.models import SchematicFile
from squid.core.unit_of_work import UnitOfWorkFactory


class SchematicMetadataRepository(Protocol):
    """Schematic metadata operations within the caller-owned transaction."""

    async def register_file(self, file: SchematicFile) -> None: ...
    async def get_file_metadata(self, sha256: str) -> SchematicFile | None: ...
    async def record_analysis(
        self,
        build_id: int,
        sha256: str,
        analysis: SchematicAnalysis,
        *,
        primary: bool,
        original_filename: str | None = None,
        uploaded_by_account_id: int | None = None,
        publication: SchematicPublication | None = None,
        launches: tuple[Launch, ...] | None = None,
    ) -> int: ...
    async def outdated_files(self, analyzer_version: str, *, limit: int) -> tuple[OutdatedSchematic, ...]: ...
    async def record_failed_analysis(self, sha256: str, analyzer_version: str) -> None: ...
    async def replace_analysis(self, analysis: SchematicAnalysis, launches: tuple[Launch, ...]) -> int: ...
    async def public_overview(self, build_id: int) -> tuple[int, StoredSchematic | None]: ...

    async def list_for_build(self, build_id: int) -> list[StoredSchematic]: ...
    async def get_for_build(self, build_id: int, schematic_id: int) -> StoredSchematic | None: ...
    async def get_featured(self, build_id: int) -> StoredSchematic | None: ...
    async def find_file_matches(
        self, sha256: str, *, scope: DuplicateScope = ALL_BUILDS, limit: int = 25
    ) -> list[StoredSchematic]: ...
    async def find_fingerprint_matches(
        self,
        fingerprint: str,
        *,
        preset: FingerprintPreset,
        analyzer_version: str,
        scope: DuplicateScope = ALL_BUILDS,
        limit: int = 25,
    ) -> list[StoredSchematic]: ...
    async def find_metric_neighbours(
        self, metrics: SchematicMetrics, *, tolerance: float, limit: int = 25, scope: DuplicateScope = ALL_BUILDS
    ) -> list[StoredSchematic]: ...
    async def record_door_cycle(self, schematic_id: int, cycle: DoorCycle, *, engine_version: str) -> None: ...


class SchematicStorageService:
    """Store schematic bytes separately from metadata transactions.

    Uploads are read back and verified before their metadata is committed. If that transaction
    fails, the content-addressed object can remain in storage for a later upload to reuse.
    """

    def __init__(
        self,
        artifacts: ArtifactStore,
        *,
        uow_factory: UnitOfWorkFactory[SchematicStorageUnitOfWork],
        actor: Actor,
    ) -> None:
        self._actor = actor
        self._artifacts = artifacts
        self._uow_factory = uow_factory

    async def put_file(self, data: bytes, *, source_format: SchematicFormat) -> str:
        """Verify content-addressed storage before committing its metadata."""
        digest = hashlib.sha256(data).hexdigest()
        object_key = f"schematics/{digest[:2]}/{digest}"
        await self._write_verified_object(digest, object_key, data)
        async with self._uow_factory() as uow:
            await uow.schematic_metadata.register_file(
                SchematicFile(
                    sha256=digest, object_key=object_key, byte_size=len(data), source_format=source_format.value
                )
            )
            await uow.commit()
        return digest

    async def get_file(self, sha256: str) -> bytes | None:
        """Read and verify registered bytes, or return None if the digest is unregistered.

        Missing or corrupt bytes for an existing metadata row raise DataIntegrityError.
        """
        async with self._uow_factory() as uow:
            row = await uow.schematic_metadata.get_file_metadata(sha256)
        if row is None:
            return None
        data = await self._artifacts.get(row.object_key, max_bytes=row.byte_size)
        if data is None or len(data) != row.byte_size or hashlib.sha256(data).hexdigest() != sha256:
            msg = f"Object storage returned corrupt or missing schematic payload {sha256}."
            raise DataIntegrityError(msg)
        return data

    async def _write_verified_object(self, digest: str, object_key: str, data: bytes) -> None:
        metadata = await self._artifacts.put(object_key, data, content_type="application/octet-stream")
        if metadata.byte_size != len(data) or metadata.sha256 not in (None, digest):
            msg = f"Object storage did not confirm schematic payload {digest}."
            raise DataIntegrityError(msg)
        stored = await self._artifacts.get(object_key, max_bytes=len(data))
        if stored is None or stored != data or hashlib.sha256(stored).hexdigest() != digest:
            msg = f"Object storage failed integrity verification for schematic payload {digest}."
            raise DataIntegrityError(msg)

    async def record_analysis(
        self,
        build_id: int,
        sha256: str,
        analysis: SchematicAnalysis,
        *,
        primary: bool,
        original_filename: str | None = None,
        publication: SchematicPublication | None = None,
        launches: tuple[Launch, ...] | None = None,
    ) -> int:
        async with (
            self._uow_factory() as uow,
            uow.builds.editing(
                actor=self._actor.linked_account_id
                if self._actor.linked_account_id is not None
                else self._actor.reference,
                operation="schematic",
                source="schematic_attachment",
            ),
        ):
            value = await uow.schematic_metadata.record_analysis(
                build_id,
                sha256,
                analysis,
                primary=primary,
                original_filename=original_filename,
                uploaded_by_account_id=self._actor.linked_account_id,
                publication=publication,
                launches=launches,
            )
            await uow.commit()
            return value

    async def outdated_files(self, analyzer_version: str, *, limit: int) -> tuple[OutdatedSchematic, ...]:
        async with self._uow_factory() as uow:
            return await uow.schematic_metadata.outdated_files(analyzer_version, limit=limit)

    async def record_failed_analysis(self, sha256: str, analyzer_version: str) -> None:
        async with self._uow_factory() as uow:
            await uow.schematic_metadata.record_failed_analysis(sha256, analyzer_version)
            await uow.commit()

    async def replace_analysis(self, analysis: SchematicAnalysis, launches: tuple[Launch, ...]) -> int:
        async with self._uow_factory() as uow:
            replaced = await uow.schematic_metadata.replace_analysis(analysis, launches)
            await uow.commit()
            return replaced

    async def public_overview(self, build_id: int) -> tuple[int, StoredSchematic | None]:
        async with self._uow_factory() as uow:
            return await uow.schematic_metadata.public_overview(build_id)

    async def list_for_build(self, build_id: int) -> list[StoredSchematic]:
        async with self._uow_factory() as uow:
            return await uow.schematic_metadata.list_for_build(build_id)

    async def get_for_build(self, build_id: int, schematic_id: int) -> StoredSchematic | None:
        async with self._uow_factory() as uow:
            return await uow.schematic_metadata.get_for_build(build_id, schematic_id)

    async def get_featured(self, build_id: int) -> StoredSchematic | None:
        async with self._uow_factory() as uow:
            return await uow.schematic_metadata.get_featured(build_id)

    async def find_file_matches(
        self, sha256: str, *, scope: DuplicateScope = ALL_BUILDS, limit: int = 25
    ) -> list[StoredSchematic]:
        async with self._uow_factory() as uow:
            return await uow.schematic_metadata.find_file_matches(sha256, scope=scope, limit=limit)

    async def find_fingerprint_matches(
        self,
        fingerprint: str,
        *,
        preset: FingerprintPreset,
        analyzer_version: str,
        scope: DuplicateScope = ALL_BUILDS,
        limit: int = 25,
    ) -> list[StoredSchematic]:
        async with self._uow_factory() as uow:
            return await uow.schematic_metadata.find_fingerprint_matches(
                fingerprint,
                preset=preset,
                analyzer_version=analyzer_version,
                scope=scope,
                limit=limit,
            )

    async def find_metric_neighbours(
        self, metrics: SchematicMetrics, *, tolerance: float, limit: int = 25, scope: DuplicateScope = ALL_BUILDS
    ) -> list[StoredSchematic]:
        async with self._uow_factory() as uow:
            return await uow.schematic_metadata.find_metric_neighbours(
                metrics, tolerance=tolerance, limit=limit, scope=scope
            )

    async def record_door_cycle(self, schematic_id: int, cycle: DoorCycle, *, engine_version: str) -> None:
        async with self._uow_factory() as uow:
            await uow.schematic_metadata.record_door_cycle(schematic_id, cycle, engine_version=engine_version)
            await uow.commit()


class SchematicStorageUnitOfWork(BuildEditingUnitOfWork, Protocol):
    @property
    def schematic_metadata(self) -> SchematicMetadataRepository: ...
