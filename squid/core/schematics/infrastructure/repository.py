"""SQLAlchemy persistence adapter for stored schematics."""

import re
from collections.abc import Callable
from dataclasses import replace

from sqlalchemy import ColumnElement, Select, and_, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from squid.core.builds.domain import BuildStatus
from squid.core.builds.infrastructure.measured_tags import MeasuredTags
from squid.core.builds.models import Build
from squid.core.schematics.application.attachments import OutdatedSchematic, SchematicPublication, StoredSchematic
from squid.core.schematics.application.duplicates import ALL_BUILDS, DuplicateScope
from squid.core.schematics.domain.components import OldestRelease
from squid.core.schematics.domain.doors.detection import DoorCycle
from squid.core.schematics.domain.flight import Launch
from squid.core.schematics.domain.models import (
    ANALYSIS_SCHEMA_VERSION,
    RELAUNCHED_SCHEMA_VERSION,
    FingerprintPreset,
    SchematicAnalysis,
    SchematicFormat,
    SchematicMetrics,
)
from squid.core.schematics.infrastructure.mapping import (
    door_cycle_to_json,
    flight_to_json,
    launches_from_json,
    launches_to_json,
    to_row_values,
    to_stored_schematic,
)
from squid.core.schematics.infrastructure.preview_publisher import PostgresSchematicPreviewRepository
from squid.core.schematics.models import BuildSchematic, SchematicFile, SchematicSimulation

_FINGERPRINT_COLUMNS = {
    FingerprintPreset.STRUCTURAL: BuildSchematic.fingerprint_structural,
    FingerprintPreset.SHAPE: BuildSchematic.fingerprint_shape,
    FingerprintPreset.EXACT: BuildSchematic.fingerprint_exact,
}


class PostgresSchematicRepository:
    """Persist schematic metadata and attachments within the caller-owned transaction."""

    def __init__(
        self,
        active_session: Callable[[], AsyncSession],
    ) -> None:
        self._active_session = active_session
        self._previews = PostgresSchematicPreviewRepository(active_session)

    async def register_file(self, file: SchematicFile) -> None:
        await self._active_session().execute(
            insert(SchematicFile)
            .values(
                sha256=file.sha256,
                object_key=file.object_key,
                byte_size=file.byte_size,
                source_format=file.source_format,
            )
            .on_conflict_do_nothing(index_elements=[SchematicFile.sha256])
        )

    async def get_file_metadata(self, sha256: str) -> SchematicFile | None:
        return await self._active_session().get(SchematicFile, sha256)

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
    ) -> int:
        """Insert or replace the analysis for this build and file, returning its attachment ID.

        Lock the build before changing its featured attachment. Selecting a primary attachment clears
        the previous generated preview and queues a replacement. publication=None preserves existing
        publication metadata when updating an attachment.

        `launches` are the ones the analysis used. None keeps what the attachment has. If it has any, its
        flight results stay too, because the analysis did not use them.
        """
        values = {
            "build_id": build_id,
            "file_sha256": sha256,
            "is_primary": primary,
            "original_filename": original_filename,
            "uploaded_by_account_id": uploaded_by_account_id,
            **to_row_values(analysis),
        }
        if publication is not None:
            values.update(
                visibility=publication.visibility.value,
                license_code=publication.license.value if publication.license is not None else None,
                rights_attested_at=publication.rights_attested_at,
                rights_attested_by_account_id=publication.rights_attested_by_account_id,
                published_at=publication.published_at,
                withdrawn_at=publication.withdrawn_at,
            )
        if launches is not None:
            values["launches"] = launches_to_json(launches)
        updatable = {key: value for key, value in values.items() if key not in ("build_id", "file_sha256")}
        statement = (
            insert(BuildSchematic)
            .values(**values)
            .on_conflict_do_update(
                index_elements=[BuildSchematic.build_id, BuildSchematic.file_sha256],
                set_=updatable,
            )
            .returning(BuildSchematic.id, BuildSchematic.launches)
        )
        session = self._active_session()
        if primary:
            await session.scalar(select(Build.id).where(Build.id == build_id).with_for_update())
            # The partial unique index allows only one primary per build, so the previous
            # holder must be demoted in the same transaction as the new one is promoted.
            await session.execute(
                update(BuildSchematic)
                .where(and_(BuildSchematic.build_id == build_id, BuildSchematic.file_sha256 != sha256))
                .values(is_primary=False)
            )
        schematic_id, kept_launches = (await session.execute(statement)).one()
        if launches is None and kept_launches:
            analysis = replace(analysis, flight=None)
        await self._record_simulations(schematic_id, analysis)
        await self._record_components(sha256, analysis)
        if primary:
            await self._previews.featured_attachment_changed(build_id)
            await MeasuredTags(session).refresh(build_id)
        await session.flush()
        return schematic_id

    async def set_launches(self, build_id: int, schematic_id: int, launches: tuple[Launch, ...]) -> None:
        """Replace an attachment's launches, drop the flights measured with the old ones and queue new ones."""
        session = self._active_session()
        written = launches_to_json(launches)
        changed = await session.scalar(
            update(BuildSchematic)
            .where(
                BuildSchematic.id == schematic_id,
                BuildSchematic.build_id == build_id,
                BuildSchematic.launches != written,
            )
            .values(launches=written, analysis_schema_version=RELAUNCHED_SCHEMA_VERSION)
            .returning(BuildSchematic.id)
        )
        if changed is not None:
            await session.execute(
                update(SchematicFile)
                .where(
                    SchematicFile.sha256
                    == select(BuildSchematic.file_sha256).where(BuildSchematic.id == changed).scalar_subquery()
                )
                .values(failed_analysis=None)
            )
            await session.execute(
                delete(SchematicSimulation).where(
                    SchematicSimulation.schematic_id == changed, SchematicSimulation.kind == "flight"
                )
            )

    async def outdated_files(self, analyzer_version: str, *, limit: int) -> tuple[OutdatedSchematic, ...]:
        target = _analysis_label(analyzer_version, ANALYSIS_SCHEMA_VERSION)
        rows = await self._active_session().execute(
            select(
                BuildSchematic.file_sha256,
                SchematicFile.source_format,
                BuildSchematic.launches,
                func.array_agg(BuildSchematic.build_id.distinct()),
            )
            .join(SchematicFile, SchematicFile.sha256 == BuildSchematic.file_sha256)
            .where(
                await self._outdated(analyzer_version, ANALYSIS_SCHEMA_VERSION),
                SchematicFile.failed_analysis.is_distinct_from(target),
            )
            .group_by(BuildSchematic.file_sha256, SchematicFile.source_format, BuildSchematic.launches)
            # Changed launches come first: someone is waiting to see them.
            .order_by(func.min(BuildSchematic.analysis_schema_version), func.min(BuildSchematic.id))
            .limit(limit)
        )
        return tuple(
            OutdatedSchematic(
                sha256, SchematicFormat(source_format), tuple(build_ids), launches=launches_from_json(launches)
            )
            for sha256, source_format, launches, build_ids in rows
        )

    async def record_failed_analysis(self, sha256: str, analyzer_version: str) -> None:
        await self._active_session().execute(
            update(SchematicFile)
            .where(SchematicFile.sha256 == sha256)
            .values(failed_analysis=_analysis_label(analyzer_version, ANALYSIS_SCHEMA_VERSION))
        )

    async def _outdated(self, analyzer_version: str, schema_version: int) -> ColumnElement[bool]:
        """Match attachments that an older engine or an older version of our reader analyzed.

        Newer analyses stay, so a rollback does not redo every file.
        """
        stored = await self._active_session().scalars(select(BuildSchematic.analyzer_version).distinct())
        older = [item for item in stored if _engine_release(item) < _engine_release(analyzer_version)]
        return or_(
            BuildSchematic.analysis_schema_version == RELAUNCHED_SCHEMA_VERSION,
            BuildSchematic.analyzer_version.in_(older),
            and_(
                BuildSchematic.analyzer_version == analyzer_version,
                BuildSchematic.analysis_schema_version < schema_version,
            ),
        )

    async def replace_analysis(self, analysis: SchematicAnalysis, launches: tuple[Launch, ...]) -> int:
        """Update the file's outdated attachments that have these launches, returning how many there were.

        Render a build again, or refresh its Discord posts, only if the new analysis changes what they show.
        """
        session = self._active_session()
        metrics = analysis.metrics
        outdated = and_(
            BuildSchematic.file_sha256 == metrics.sha256,
            BuildSchematic.launches == launches_to_json(launches),
            await self._outdated(analysis.analyzer_version, analysis.analysis_schema_version),
        )
        # Lock builds before attachments, as record_analysis does.
        await session.execute(
            select(Build.id)
            .where(Build.id.in_(select(BuildSchematic.build_id).where(outdated)))
            .order_by(Build.id)
            .with_for_update()
        )
        attachments = (
            await session.scalars(select(BuildSchematic).where(outdated).order_by(BuildSchematic.id).with_for_update())
        ).all()
        if not attachments:
            return 0
        # Older releases could mistake the format, which names the downloaded file.
        await session.execute(
            update(SchematicFile)
            .where(SchematicFile.sha256 == metrics.sha256, SchematicFile.source_format != metrics.source_format.value)
            .values(source_format=metrics.source_format.value)
        )
        redrawn: list[int] = []
        resized: list[int] = []
        for row in attachments:
            old_size = (row.width, row.height, row.length)
            new_size = (metrics.dimensions.width, metrics.dimensions.height, metrics.dimensions.length)
            if row.block_counts is not None:
                same_blocks = row.block_counts == metrics.block_counts
            else:
                same_blocks = (row.block_count, row.palette_size) == (metrics.block_count, metrics.palette_size)
            if row.is_primary and old_size != new_size:
                resized.append(row.build_id)
            if row.is_primary and (old_size != new_size or not same_blocks):
                redrawn.append(row.build_id)
            for column, value in to_row_values(analysis).items():
                setattr(row, column, value)
            await self._record_simulations(row.id, analysis)
        await self._record_components(metrics.sha256, analysis)
        await session.flush()
        for build_id in redrawn:
            await self._previews.queue_render(build_id)
        for build_id in resized:
            # Build cards show the size, and rendering may be off.
            await session.execute(select(func.upsert_discord_sync_request("build", str(build_id), "refresh")))
        await MeasuredTags(session).refresh_reanalyzed([row.build_id for row in attachments if row.is_primary])
        return len(attachments)

    async def public_overview(self, build_id: int) -> tuple[int, StoredSchematic | None]:
        overview = (
            select(
                func.count().label("total"),
                func.max(BuildSchematic.id).filter(BuildSchematic.is_primary).label("primary_id"),
            )
            .where(BuildSchematic.build_id == build_id, BuildSchematic.public())
            .subquery()
        )
        count, primary, source_format, byte_size = (
            await self._active_session().execute(
                select(overview.c.total, BuildSchematic, SchematicFile.source_format, SchematicFile.byte_size)
                .select_from(overview)
                .outerjoin(BuildSchematic, BuildSchematic.id == overview.c.primary_id)
                .outerjoin(SchematicFile, SchematicFile.sha256 == BuildSchematic.file_sha256)
                .options(selectinload(BuildSchematic.simulations))
            )
        ).one()
        return count, to_stored_schematic(
            primary, source_format=source_format, byte_size=byte_size
        ) if primary else None

    async def list_for_build(self, build_id: int) -> list[StoredSchematic]:
        return await self._fetch(self._joined().where(BuildSchematic.build_id == build_id))

    async def get_for_build(self, build_id: int, schematic_id: int) -> StoredSchematic | None:
        found = await self._fetch(
            self._joined().where(
                BuildSchematic.build_id == build_id,
                BuildSchematic.id == schematic_id,
            )
        )
        return found[0] if found else None

    async def get_featured(self, build_id: int) -> StoredSchematic | None:
        """Select the primary attachment as featured, with no fallback to secondary attachments."""
        found = await self._fetch(
            self._joined().where(and_(BuildSchematic.build_id == build_id, BuildSchematic.is_primary)).limit(1)
        )
        return found[0] if found else None

    async def find_file_matches(
        self,
        sha256: str,
        *,
        scope: DuplicateScope = ALL_BUILDS,
        limit: int = 25,
    ) -> list[StoredSchematic]:
        """Find attachments pointing at the same content-addressed file."""
        statement = self._comparable(scope).where(BuildSchematic.file_sha256 == sha256)
        return await self._fetch(statement.limit(limit))

    async def find_fingerprint_matches(
        self,
        fingerprint: str,
        *,
        preset: FingerprintPreset,
        analyzer_version: str,
        scope: DuplicateScope = ALL_BUILDS,
        limit: int = 25,
    ) -> list[StoredSchematic]:
        """Return matches produced by the same analyzer version.

        Fingerprint definitions can change between engine releases, so comparisons exclude other versions.
        """
        column = _FINGERPRINT_COLUMNS[preset]
        statement = self._comparable(scope).where(
            and_(column == fingerprint, BuildSchematic.analyzer_version == analyzer_version)
        )
        return await self._fetch(statement.limit(limit))

    async def find_metric_neighbours(
        self,
        metrics: SchematicMetrics,
        *,
        tolerance: float,
        limit: int = 25,
        scope: DuplicateScope = ALL_BUILDS,
    ) -> list[StoredSchematic]:
        """Shortlist candidates by block count and approximate size, closest block count first.

        At least one stored axis must be near one requested extent; this does not compare all three
        dimensions as a set. Pairwise analysis makes the eventual similarity decision.
        """
        blocks = metrics.block_count
        low, high = int(blocks * (1 - tolerance)), int(blocks * (1 + tolerance)) + 1
        sorted_dimensions = sorted((metrics.dimensions.width, metrics.dimensions.height, metrics.dimensions.length))
        span = max(1, int(max(sorted_dimensions) * tolerance))
        statement = self._comparable(scope).where(
            and_(
                BuildSchematic.block_count.between(low, high),
                # Match any axis against any requested extent to keep rotated candidates eligible.
                or_(*(_dimension_within(value, span) for value in sorted_dimensions)),
            )
        )
        return await self._fetch(statement.order_by(func.abs(BuildSchematic.block_count - blocks)).limit(limit))

    async def record_door_cycle(self, schematic_id: int, cycle: DoorCycle, *, engine_version: str) -> None:
        measured = {"engine_version": engine_version, "result": door_cycle_to_json(cycle)}
        await self._active_session().execute(
            insert(SchematicSimulation)
            .values(schematic_id=schematic_id, kind="door", engine="nucleation", **measured)
            .on_conflict_do_update(
                index_elements=[SchematicSimulation.schematic_id, SchematicSimulation.kind, SchematicSimulation.engine],
                set_=measured,
            )
        )

    async def _record_simulations(self, schematic_id: int, analysis: SchematicAnalysis) -> None:
        """Store what an analysis simulated. What it could not measure keeps its earlier result.

        A door it could not time may have been timed with a control that someone chose.
        """
        if analysis.door is not None and analysis.door.cycle is not None:
            await self.record_door_cycle(schematic_id, analysis.door.cycle, engine_version=analysis.analyzer_version)
        if analysis.flight is None:
            return
        session = self._active_session()
        await session.execute(
            delete(SchematicSimulation).where(
                SchematicSimulation.schematic_id == schematic_id, SchematicSimulation.kind == "flight"
            )
        )
        if analysis.flight.engines:
            await session.execute(
                insert(SchematicSimulation),
                [
                    {
                        "schematic_id": schematic_id,
                        "kind": "flight",
                        "engine": run.engine,
                        "engine_version": run.engine_version,
                        "result": flight_to_json(run),
                    }
                    for run in analysis.flight.engines
                ],
            )

    async def _record_components(self, sha256: str, analysis: SchematicAnalysis) -> None:
        # A draft analyzed by an older release has no layout, and must not clear a newer one.
        if analysis.layout is None:
            return
        oldest = OldestRelease.measure(analysis.metrics.block_counts)
        await self._active_session().execute(
            update(SchematicFile)
            .where(SchematicFile.sha256 == sha256)
            .values(
                layout=analysis.layout.parts,
                oldest_release=oldest.release if oldest else None,
                oldest_release_component=oldest.component if oldest else None,
            )
        )

    @staticmethod
    def _joined() -> Select[BuildSchematic, str, int]:
        """Select an attachment together with the two facts that live on its file row."""
        return (
            select(BuildSchematic, SchematicFile.source_format, SchematicFile.byte_size)
            .join(SchematicFile, BuildSchematic.file_sha256 == SchematicFile.sha256)
            .options(selectinload(BuildSchematic.simulations))
        )

    @classmethod
    def _comparable(cls, scope: DuplicateScope) -> Select[BuildSchematic, str, int]:
        statement = cls._joined()
        if scope.exclude_build_id is not None:
            statement = statement.where(BuildSchematic.build_id != scope.exclude_build_id)
        if scope.public_only:
            statement = statement.join(Build, Build.id == BuildSchematic.build_id).where(
                Build.submission_status == BuildStatus.APPROVED,
                BuildSchematic.visibility.in_(("public_view", "public_download")),
                BuildSchematic.withdrawn_at.is_(None),
            )
        return statement

    async def _fetch(self, statement: Select[BuildSchematic, str, int]) -> list[StoredSchematic]:
        session = self._active_session()
        rows = (await session.execute(statement)).all()
        return [
            to_stored_schematic(row, source_format=source_format, byte_size=byte_size)
            for row, source_format, byte_size in rows
        ]


def _engine_release(analyzer_version: str) -> tuple[int, ...]:
    """Read the numbers in a version such as `nucleation-0.22.0`. An unknown version is older than any other."""
    return tuple(map(int, re.findall(r"\d+", analyzer_version)))


def _analysis_label(analyzer_version: str, schema_version: int) -> str:
    return f"{analyzer_version}/{schema_version}"


def _dimension_within(value: int, span: int) -> ColumnElement[bool]:
    """Match rows any of whose extents is within `span` of `value`."""
    return or_(
        BuildSchematic.width.between(value - span, value + span),
        BuildSchematic.height.between(value - span, value + span),
        BuildSchematic.length.between(value - span, value + span),
    )
