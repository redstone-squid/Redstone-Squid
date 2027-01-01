"""Retain original uploads and validate them before submission finalization.

Sources survive process restarts and can be shared by several drafts. The worker
analyzes pending sources without modifying their contents; finalization uses the
persisted analysis and the original content-addressed file.
"""

import hashlib
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID, uuid4

import anyio

from squid.core.actors import Actor, WorkerActor
from squid.core.artifacts import ArtifactStore
from squid.core.builds.application.ports import BuildUnitOfWork
from squid.core.builds.domain.models import SchematicDuplicateInfo, SchematicDuplicateSource
from squid.core.builds.domain.version_spec import VersionSpec
from squid.core.builds.models import Build
from squid.core.errors import DataIntegrityError, InvalidStateError, NotFoundError, ValidationError
from squid.core.schematics.application import IngestedSchematic, IngestRequest
from squid.core.schematics.application.duplicates import ALL_BUILDS, DuplicateCandidate, DuplicateScope, DuplicateTier
from squid.core.schematics.domain.components import ComponentEvidence, OldestRelease
from squid.core.schematics.domain.flight import MAX_LAUNCHES, Launch
from squid.core.schematics.domain.models import SCHEMATIC_FILE_SCHEMA_MAX_BYTES, SchematicAnalysis, SchematicMetrics
from squid.core.schematics.errors import InvalidSchematicError, SchematicTooLargeError, SchematicWorkerCrashedError
from squid.core.submissions.application.artifact_readiness import DraftSchematicSnapshot
from squid.core.submissions.application.drafts import (
    DraftUnitOfWork,
    StoredDraft,
    SubmissionDraftService,
    draft_actor_id,
)
from squid.core.submissions.application.schematic_inference import (
    SchematicSubmissionInference,
    SchematicSubmissionSuggestions,
)
from squid.core.submissions.domain.schematics import DraftSchematic, DraftSchematicState
from squid.core.tags.official import OFFICIAL_TAGS
from squid.core.unit_of_work import UnitOfWorkFactory

logger = logging.getLogger(__name__)

# Finalization waits for this check, and its claim lasts five minutes.
_DUPLICATE_CHECK_SECONDS = 60


@dataclass(frozen=True, slots=True)
class DraftEvidence:
    measurements: SchematicMetrics | None
    matching_builds: tuple[int, ...]
    conflicts: tuple[tuple[str, str], ...]
    too_new: OldestRelease | None = None
    """A component added after the oldest Java release the draft claims."""

    @classmethod
    def assess(
        cls, draft: StoredDraft, measurements: SchematicMetrics | None, matches: tuple[int, ...]
    ) -> DraftEvidence:
        """Flag contradictory claims without treating the whole capture as the mechanism."""
        answers = draft.snapshot.answers
        restrictions = answers.get("restrictions")
        keys = {key for key in restrictions if isinstance(key, str)} if isinstance(restrictions, list) else set()
        conflicts: list[tuple[str, str]] = []
        patterns = answers.get("patterns")
        pattern_keys = {key for key in patterns if isinstance(key, str)} if isinstance(patterns, list) else set()
        for key in sorted(keys):
            tag = OFFICIAL_TAGS.get(key)
            if tag and (
                other := tag.conflict(pattern_keys, skydoor=answers.get("door_orientation") in ("skydoor", "trapdoor"))
            ):
                conflicts.append((tag.name, other))
        for property_name in ("directional", "locational"):
            negative = OFFICIAL_TAGS.get(f"not_{property_name}")
            if negative and negative.key in keys:
                conflicts.extend(
                    (negative.name, tag.name)
                    for key in (property_name, f"{property_name}_with_fixes")
                    if key in keys and (tag := OFFICIAL_TAGS.get(key))
                )
        if measurements:
            for key, block in ComponentEvidence.measure(
                measurements.block_counts, measurements.block_count, measurements.entity_count, draft.snapshot.category
            ).conflicts.items():
                if key in keys and (tag := OFFICIAL_TAGS.get(key)):
                    conflicts.append((tag.name, block))
        too_new = OldestRelease.measure(measurements.block_counts) if measurements else None
        claimed = answers.get("version_spec")
        if too_new and not (claimed and VersionSpec.from_json(claimed).claims_before(too_new.release)):
            too_new = None
        return cls(measurements, matches, tuple(conflicts), too_new)


@dataclass(frozen=True, slots=True)
class SchematicLookalike:
    """A public build whose schematic resembles an upload."""

    build_id: int
    title: str
    tier: DuplicateTier


def _title(build: Build) -> str:
    return build.catalogue_name.distinct(build.display_name) or build.catalogue_name.reference


class DraftSchematicIngestor(Protocol):
    """Analyze supplied files and compare them with the schematics of existing builds."""

    async def ingest(self, request: IngestRequest) -> IngestedSchematic: ...

    async def find_duplicates(
        self, ingested: IngestedSchematic, *, scope: DuplicateScope = ALL_BUILDS
    ) -> list[DuplicateCandidate]: ...


class DraftSchematicRepository(Protocol):
    """Persist source identity and draft references before accepting storage side effects."""

    async def read_for_draft(self, draft_id: UUID) -> DraftSchematicSnapshot: ...

    async def analysis_for_draft(self, draft_id: UUID, upload_id: UUID) -> SchematicAnalysis | None: ...

    async def public_matches(self, analysis: SchematicAnalysis, *, exclude: int | None) -> tuple[int, ...]: ...

    async def pending(self, *, limit: int) -> tuple[DraftSchematic, ...]: ...

    async def finish_analysis(
        self, source: DraftSchematic, result: IngestedSchematic | None, *, error: str | None = None, retry: bool = False
    ) -> None: ...

    async def register(self, draft: StoredDraft, source: DraftSchematic, actor_id: int) -> DraftSchematic: ...

    async def finish_upload(self, upload_id: UUID, *, succeeded: bool) -> None: ...

    async def list(self, draft_id: UUID) -> tuple[DraftSchematic, ...]: ...

    async def select_primary(self, draft: StoredDraft, upload_id: UUID) -> None: ...

    async def set_launches(self, draft: StoredDraft, upload_id: UUID, launches: tuple[Launch, ...]) -> None: ...

    async def discard(self, draft: StoredDraft, upload_id: UUID) -> None: ...

    async def attach(self, source: StoredDraft, destination: StoredDraft, upload_id: UUID) -> None: ...

    async def cleanup_candidates(self, *, limit: int) -> tuple[UUID, ...]: ...

    async def mark_deleted(self, upload_id: UUID) -> None: ...


class DraftSchematicService:
    """Retain private sources and let their owners resolve selection and upload failures."""

    def __init__(
        self,
        drafts: SubmissionDraftService,
        artifacts: ArtifactStore,
        *,
        uow_factory: UnitOfWorkFactory[DraftSchematicUnitOfWork],
        max_bytes: int = SCHEMATIC_FILE_SCHEMA_MAX_BYTES,
        ingestor: DraftSchematicIngestor | None = None,
        inference: SchematicSubmissionInference | None = None,
        actor: Actor,
    ) -> None:
        self._actor = actor
        if not 0 < max_bytes <= SCHEMATIC_FILE_SCHEMA_MAX_BYTES:
            message = "Schematic upload limit exceeds the supported range."
            raise InvalidStateError(message)
        self._inference = inference
        self._ingestor = ingestor
        self._drafts = drafts
        self._uow_factory = uow_factory
        self._artifacts = artifacts
        self.max_bytes = max_bytes

    async def reserve(self, draft_id: UUID, *, filename: str, upload_id: UUID) -> DraftSchematic:
        """Retain a source slot before downloading, so failed downloads remain actionable."""
        actor = self._actor
        async with self._uow_factory() as uow:
            if not filename.strip() or len(filename) > 255 or upload_id.int == 0:
                message = "A schematic reservation needs a valid filename and identifier."
                raise ValidationError(message)
            draft = await self._drafts.get_accessible_in(uow, draft_id, actor)
            result = await uow.draft_schematics.register(
                draft,
                DraftSchematic(upload_id, filename.strip(), None, None, DraftSchematicState.UPLOADING),
                draft_actor_id(actor),
            )
            await uow.commit()
            return result

    async def fail(self, draft_id: UUID, upload_id: UUID) -> None:
        """Record a failed source download without dropping the attachment from the draft."""
        actor = self._actor
        async with self._uow_factory() as uow:
            await self._drafts.get_accessible_in(uow, draft_id, actor)
            if not any(item.id == upload_id for item in await uow.draft_schematics.list(draft_id)):
                raise NotFoundError
            await uow.draft_schematics.finish_upload(upload_id, succeeded=False)
            await uow.commit()

    async def upload(
        self, draft_id: UUID, *, filename: str, data: bytes, upload_id: UUID | None = None
    ) -> DraftSchematic:
        """Retain bounded source bytes; retrying the same ID requires the same content."""
        actor = self._actor
        if (
            not 0 < len(data) <= self.max_bytes
            or not filename.strip()
            or len(filename) > 255
            or (upload_id is not None and upload_id.int == 0)
        ):
            message = "A schematic needs a filename and source bytes within the upload limit."
            raise ValidationError(message)
        source = DraftSchematic(
            upload_id or uuid4(),
            filename.strip(),
            hashlib.sha256(data).hexdigest(),
            len(data),
            DraftSchematicState.UPLOADING,
        )
        async with self._uow_factory() as uow:
            draft = await self._drafts.get_accessible_in(uow, draft_id, actor)
            retained = await uow.draft_schematics.register(draft, source, draft_actor_id(actor))
            await uow.commit()
        if retained.state not in {
            DraftSchematicState.PENDING,
            DraftSchematicState.READY,
            DraftSchematicState.REJECTED,
        }:
            try:
                # The cleanup grace period is longer than this bounded storage operation.
                with anyio.fail_after(60):
                    await self._artifacts.put(source.object_key, data, content_type="application/octet-stream")
            except Exception:
                await self._finish_upload(source.id, succeeded=False)
                raise
            await self._finish_upload(source.id, succeeded=True)
        return next(item for item in await self.list(draft_id) if item.id == source.id)

    async def list(self, draft_id: UUID) -> tuple[DraftSchematic, ...]:
        """Read private source metadata after checking current access."""
        actor = self._actor
        async with self._uow_factory() as uow:
            await self._drafts.get_accessible_in(uow, draft_id, actor)
            return await uow.draft_schematics.list(draft_id)

    async def evidence(self, draft_id: UUID) -> DraftEvidence:
        """Check the selected schematic against the draft and public catalogue."""
        async with self._uow_factory() as uow:
            draft = await self._drafts.get_accessible_in(uow, draft_id, self._actor)
            files = [source for source in await uow.draft_schematics.list(draft_id) if not source.discarded]
            primary = next((source for source in files if source.primary or len(files) == 1), None)
            if primary and (analysis := await uow.draft_schematics.analysis_for_draft(draft_id, primary.id)):
                exclude = draft.edit_source.build_id if draft.edit_source else None
                matches = await uow.draft_schematics.public_matches(analysis, exclude=exclude)
                return DraftEvidence.assess(draft, analysis.metrics, matches)
            return DraftEvidence.assess(draft, None, ())

    async def duplicates(self, draft_id: UUID) -> Sequence[SchematicDuplicateInfo]:
        """Find builds whose schematics resemble the draft's files, closest first.

        The result can name unpublished builds, so only workers may ask. Files not checked
        within the time limit are left out, as is the build this draft iterates on.
        """
        self._actor.require_worker()
        if self._ingestor is None:
            return []
        async with self._uow_factory() as uow:
            draft = await uow.submission_drafts.get(draft_id)
            files = [
                (source, IngestedSchematic(source.sha256, analysis))
                for source in await uow.draft_schematics.list(draft_id)
                if source.sha256 is not None
                and (analysis := await uow.draft_schematics.analysis_for_draft(draft_id, source.id)) is not None
            ]
        predecessor_id = draft.predecessor_id if draft is not None else None

        matches: list[tuple[DraftSchematic, DuplicateCandidate]] = []
        with anyio.move_on_after(_DUPLICATE_CHECK_SECONDS) as budget:
            for source, ingested in files:
                found = await self._ingestor.find_duplicates(ingested, scope=DuplicateScope(predecessor_id))
                matches.extend((source, candidate) for candidate in found)
        if budget.cancelled_caught:
            logger.warning("Ran out of time checking draft %s for duplicate schematics", draft_id)
        if not matches:
            return []

        async with self._uow_factory() as uow:
            builds = await uow.builds.get_many(list({candidate.build_id for _, candidate in matches}))
            titles = {build.id: _title(build) for build in builds}
        matches.sort(key=lambda match: (match[1].rank, match[1].build_id))
        sources: dict[int, list[SchematicDuplicateSource]] = {}
        evidence: list[SchematicDuplicateInfo] = []
        for source, candidate in matches:
            build_id = candidate.build_id
            if build_id not in titles:
                continue  # Deleted since the comparison.
            if build_id not in sources:
                sources[build_id] = []
                evidence.append(
                    {
                        "build_id": build_id,
                        "title": titles[build_id],
                        "tier": candidate.tier,
                        "footprint_distance": candidate.footprint_distance,
                        "source_attachments": sources[build_id],
                    }
                )
            sources[build_id].append({"attachment_id": str(source.id), "filename": source.filename})
        return evidence

    async def lookalikes(self, draft_id: UUID, upload_id: UUID) -> tuple[SchematicLookalike, ...]:
        """Find public builds one file resembles, closest first, for the submitter of a new build.

        An edit or a new version already names the build it follows, so those drafts have none.
        """
        async with self._uow_factory() as uow:
            draft = await self._drafts.get_accessible_in(uow, draft_id, self._actor)
            analysis = await uow.draft_schematics.analysis_for_draft(draft_id, upload_id)
        if (
            self._ingestor is None
            or analysis is None
            or draft.edit_source is not None
            or draft.predecessor_id is not None
        ):
            return ()
        found = await self._ingestor.find_duplicates(
            IngestedSchematic(analysis.metrics.sha256, analysis), scope=DuplicateScope(public_only=True)
        )
        if not found:
            return ()
        async with self._uow_factory() as uow:
            builds = {build.id: build for build in await uow.builds.get_many([match.build_id for match in found])}
        return tuple(
            SchematicLookalike(match.build_id, _title(builds[match.build_id]), match.tier)
            for match in found
            if match.build_id in builds
        )

    async def suggestions(
        self, draft_id: UUID, upload_id: UUID, *, empty_only: bool = False
    ) -> SchematicSubmissionSuggestions:
        """Read private evidence for one retained file without changing the draft."""
        actor = self._actor
        async with self._uow_factory() as uow:
            draft = await self._drafts.get_accessible_in(uow, draft_id, actor)
            source = next(
                (
                    item
                    for item in await uow.draft_schematics.list(draft_id)
                    if item.id == upload_id and not item.discarded
                ),
                None,
            )
            if source is None:
                raise NotFoundError
            analysis = await uow.draft_schematics.analysis_for_draft(draft_id, upload_id)
        if self._inference is None:
            message = "Schematic submission inference is unavailable."
            raise InvalidStateError(message)
        return await self._inference.suggest(draft, source.id, source.state, analysis, empty_only=empty_only)

    async def select_primary(self, draft_id: UUID, upload_id: UUID) -> None:
        """Choose one retained source explicitly when several schematics are attached."""
        actor = self._actor
        async with self._uow_factory() as uow:
            await uow.draft_schematics.select_primary(
                await self._drafts.get_accessible_in(uow, draft_id, actor), upload_id
            )
            await uow.commit()

    async def set_launches(self, draft_id: UUID, upload_id: UUID, launches: tuple[Launch, ...]) -> None:
        """Say how to start a flying machine, replacing what was said before, and measure it again that way."""
        if len(launches) > MAX_LAUNCHES:
            message = f"A flying machine can have at most {MAX_LAUNCHES} launches."
            raise ValidationError(message)
        async with self._uow_factory() as uow:
            draft = await self._drafts.get_accessible_in(uow, draft_id, self._actor)
            await uow.draft_schematics.set_launches(draft, upload_id, launches)
            await uow.commit()

    async def discard(self, draft_id: UUID, upload_id: UUID) -> None:
        """Remove one draft's reference while preserving references from other drafts."""
        actor = self._actor
        async with self._uow_factory() as uow:
            await uow.draft_schematics.discard(await self._drafts.get_accessible_in(uow, draft_id, actor), upload_id)
            await uow.commit()

    async def attach(self, source_id: UUID, destination_id: UUID, upload_id: UUID) -> None:
        """Share a supplied file only between drafts the caller can currently access."""
        actor = self._actor
        async with self._uow_factory() as uow:
            source = await self._drafts.get_accessible_in(uow, source_id, actor)
            destination = await self._drafts.get_accessible_in(uow, destination_id, actor)
            await uow.draft_schematics.attach(source, destination, upload_id)
            await uow.commit()

    async def process_pending(self, *, limit: int = 4) -> None:
        """Analyze retained uploads outside transactions, including uploads from older releases.

        Pending rows are durable work. A cancelled worker leaves them pending; duplicate
        analysis by multiple workers is harmless because source identity is immutable and
        completion only updates pending rows. Invalid files become actionable rejections.
        Infrastructure failures remain pending and do not prevent later files progressing.
        """
        self._actor.require_worker()
        if self._ingestor is None:
            return
        async with self._uow_factory() as uow:
            sources = await uow.draft_schematics.pending(limit=limit)
        for source in sources:
            result = None
            error = None
            retry = False
            try:
                data = await self._source_bytes(source)
                result = await self._ingestor.ingest(IngestRequest(data, source.filename, launches=source.launches))
            except (InvalidSchematicError, SchematicTooLargeError, SchematicWorkerCrashedError) as exc:
                error = str(exc)
                logger.warning("Rejected draft schematic %s: %s", source.id, error)
            except Exception as exc:
                logger.exception("Could not process draft schematic %s; will retry", source.id)
                error = str(exc)
                retry = True
            async with self._uow_factory() as uow:
                await uow.draft_schematics.finish_analysis(source, result, error=error, retry=retry)
                await uow.commit()
            if result is not None:
                logger.info("Processed draft schematic %s", source.id)

    async def _source_bytes(self, source: DraftSchematic) -> bytes:
        data = await self._artifacts.get(source.object_key, max_bytes=self.max_bytes)
        if data is None or len(data) != source.byte_size or hashlib.sha256(data).hexdigest() != source.sha256:
            message = "Stored schematic source is missing or corrupt."
            raise DataIntegrityError(message)
        return data

    async def cleanup(self, *, limit: int = 20) -> None:
        """Delete unreferenced quarantine objects, retaining failed deletions for the next pass."""
        self._actor.require_worker()
        async with self._uow_factory() as uow:
            upload_ids = await uow.draft_schematics.cleanup_candidates(limit=limit)
            await uow.commit()
        for upload_id in upload_ids:
            await self._artifacts.delete(f"submissions/quarantine/{upload_id}")
            async with self._uow_factory() as uow:
                await uow.draft_schematics.mark_deleted(upload_id)
                await uow.commit()

    async def _finish_upload(self, upload_id: UUID, *, succeeded: bool) -> None:
        async with self._uow_factory() as uow:
            await uow.draft_schematics.finish_upload(upload_id, succeeded=succeeded)
            await uow.commit()

    async def read_for_draft(self, draft_id: UUID) -> DraftSchematicSnapshot:
        """Read retained schematic state for submission preparation."""
        async with self._uow_factory() as uow:
            if not isinstance(self._actor, WorkerActor):
                await self._drafts.get_accessible_in(uow, draft_id, self._actor)
            return await uow.draft_schematics.read_for_draft(draft_id)


class DraftSchematicUnitOfWork(BuildUnitOfWork, DraftUnitOfWork, Protocol):
    @property
    def draft_schematics(self) -> DraftSchematicRepository: ...
