"""SQLAlchemy persistence adapter for Minecraft versions."""

import builtins
from collections.abc import Callable
from dataclasses import replace

from sqlalchemy import ColumnElement, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from whenever import Instant

from squid.core.builds.domain.release_claims import BuildCompatibility
from squid.core.builds.models import Build
from squid.core.errors import ConflictError
from squid.core.i18n import tr
from squid.core.records.infrastructure.reads import RecordVersionAlias
from squid.core.search.models import SearchDocument
from squid.core.versions.domain import Edition, MinecraftVersion, VersionEntry
from squid.core.versions.errors import InvalidVersionError, VersionExistsError, VersionInUseError
from squid.core.versions.models import Version

_UNIQUE_VIOLATION = "23505"
_FOREIGN_KEY_VIOLATION = "23503"


class PostgresVersionRepository:
    """Stage versions and query the catalog in the caller's transaction."""

    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session

    async def add(
        self, version: MinecraftVersion, *, released_at: Instant | None = None, breaks_compatibility: bool = False
    ) -> VersionEntry:
        """Stage a new version; the caller must commit to save it.

        Raises VersionExistsError when the catalogue already has the release.
        """
        await self._active_session().execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended("build compatibility", 0)))
        )
        row = Version(
            edition=version.edition,
            label=version.number,
            release_kind=version.release_kind,
            sort_order=await self._position(version),
            released_at=released_at,
            breaks_compatibility=breaks_compatibility,
        )
        self._active_session().add(row)
        await self._flush(version)
        await self._active_session().execute(select(func.refresh_build_compatibility(None)))
        return self._to_entry(row)

    async def get(self, version_id: int) -> VersionEntry | None:
        row = await self._locked_release(version_id)
        return None if row is None else self._to_entry(row)

    async def _locked_release(self, version_id: int) -> Version | None:
        # Corrections derive the new entry from the first read. Keep its catalogue
        # and build declarations stable through the final projection refresh.
        session = self._active_session()
        await session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended("build compatibility", 0))))
        return await session.get(Version, version_id, populate_existing=True)

    async def update(self, entry: VersionEntry) -> VersionEntry | None:
        """Overwrite an entry in place, so builds and records that use it follow the correction.

        Returns None for an unknown entry. Raises VersionExistsError for a duplicate,
        or ConflictError when a custom record alias prevents changing editions.
        """
        row = await self._locked_release(entry.id)
        if row is None:
            return None
        previous_label = row.name
        edition_changed = row.edition != entry.version.edition
        if edition_changed:
            # The automatic shortcut can be recalculated; staff must retarget a custom alias.
            await self._active_session().execute(
                update(RecordVersionAlias)
                .where(RecordVersionAlias.version_id == row.id, RecordVersionAlias.name == "up_to_date")
                .values(version_id=None)
            )
        position = await self._position(entry.version, exclude=row.id)
        if row.name != str(entry.version) or row.sort_order != position:
            await self._correct_claim_bounds(row, replace(entry.version, position=position))
        row.edition = entry.version.edition
        row.label = entry.version.number
        row.release_kind = entry.version.release_kind
        row.sort_order = position
        row.data_version = entry.data_version
        row.released_at = entry.released_at
        row.breaks_compatibility = entry.breaks_compatibility
        try:
            await self._flush(entry.version)
        except IntegrityError as error:
            if edition_changed and getattr(error.orig, "sqlstate", None) == _FOREIGN_KEY_VIOLATION:
                raise ConflictError(
                    tr(
                        t"versions-record-alias-edition-conflict = Move this release's record aliases before changing its edition."
                    ),
                    context={"version_id": entry.id},
                ) from error
            raise
        await self._active_session().execute(select(func.refresh_build_compatibility(None)))
        if row.name != previous_label:
            # Record documents at this release show its number.
            await self._active_session().execute(
                select(
                    func.upsert_search_projection_requests(
                        "record", func.array_agg(SearchDocument.source_key), "upsert"
                    )
                ).where(SearchDocument.resource_kind == "record", SearchDocument.source_key.endswith(f"@{entry.id}"))
            )
        return self._to_entry(row)

    async def delete(self, version_id: int) -> bool:
        """Delete an entry, returning False when it does not exist.

        Raises VersionInUseError when builds or records still refer to it.
        """
        session = self._active_session()
        row = await self._locked_release(version_id)
        if row is None:
            return False
        if await session.scalar(select(select(Build.id).where(self._bound_matches(row)).exists())):
            raise VersionInUseError(row.id)
        await session.delete(row)
        try:
            await session.flush()
        except IntegrityError as error:
            if getattr(error.orig, "sqlstate", None) in {_FOREIGN_KEY_VIOLATION, "23001"}:
                raise VersionInUseError(version_id) from error
            raise
        await session.execute(select(func.refresh_build_compatibility(None)))
        return True

    @staticmethod
    def _bound_matches(row: Version) -> ColumnElement[bool]:
        return Build.release_declaration.contains(
            {"editions": [{"edition": row.edition, "claims": [{"first": row.label}]}]}
        ) | Build.release_declaration.contains(
            {"editions": [{"edition": row.edition, "claims": [{"last": row.label}]}]}
        )

    async def _correct_claim_bounds(self, row: Version, corrected: MinecraftVersion) -> None:
        session = self._active_session()
        affected = (
            await session.execute(
                select(Build.id, Build.release_declaration)
                .where(self._bound_matches(row))
                .order_by(Build.id)
                .with_for_update()
            )
        ).all()
        if not affected:
            return
        if corrected.edition != row.edition or corrected.release_kind != row.release_kind:
            msg = "Move the build's release claims before changing their endpoint's edition or release series."
            raise ConflictError(msg, public_context={"version_id": row.id, "build_id": affected[0].id})

        catalogue = {str(entry.version): entry.version for entry in await self.list(corrected.edition)}
        del catalogue[row.name]
        catalogue[str(corrected)] = corrected
        for build_id, value in affected:
            declaration = BuildCompatibility.from_json(value)
            entries = []
            for entry in declaration.editions:
                if entry.edition != corrected.edition:
                    entries.append(entry)
                    continue
                claims = tuple(
                    replace(
                        claim,
                        first=corrected.number if claim.first == row.label else claim.first,
                        last=corrected.number if claim.last == row.label else claim.last,
                    )
                    for claim in entry.claims
                )
                for claim in claims:
                    if claim.kind == "between" and corrected.number in (claim.first, claim.last):
                        try:
                            claim.select(entry.edition, catalogue)
                        except InvalidVersionError as error:
                            msg = "This catalogue position reverses a build's release range. Adjust its bounds first."
                            raise ConflictError(
                                msg, public_context={"version_id": row.id, "build_id": build_id}
                            ) from error
                entries.append(replace(entry, claims=claims))
            if row.label != corrected.number:
                await session.execute(
                    update(Build)
                    .where(Build.id == build_id)
                    .values(release_declaration=BuildCompatibility(tuple(entries)).to_json())
                )

    async def list(self, edition: Edition | None = None) -> builtins.list[VersionEntry]:
        statement = select(Version)
        if edition is not None:
            statement = statement.where(Version.edition == edition)
        statement = statement.order_by(Version.edition.desc(), Version.sort_order)
        return [self._to_entry(row) for row in (await self._active_session().scalars(statement)).all()]

    async def _position(self, version: MinecraftVersion, *, exclude: int | None = None) -> int:
        if version.position is not None:
            return version.position
        entries = await self.list(version.edition)
        # Leave space for later insertions without exceeding PostgreSQL INTEGER.
        lower, upper = -(2**31), 2**31 - 1
        prior = None
        for entry in entries:
            if entry.id == exclude:
                continue
            following = entry.version.position
            assert following is not None
            if entry.version.number_key >= version.number_key:
                if prior is None:
                    if following > lower:
                        return max(lower, following - 1024)
                    break
                if following - prior < 2:
                    break
                return (prior + following) // 2
            prior = following
        else:
            if prior is None or prior < upper:
                return min(upper, (prior or 0) + 1024)
        msg = "Choose a catalogue position for this release."
        raise ConflictError(msg)

    async def _flush(self, version: MinecraftVersion) -> None:
        try:
            await self._active_session().flush()
        except IntegrityError as error:
            if getattr(error.orig, "sqlstate", None) == _UNIQUE_VIOLATION:
                raise VersionExistsError(str(version)) from error
            raise

    @staticmethod
    def _to_entry(row: Version) -> VersionEntry:
        return VersionEntry(
            id=row.id,
            version=row.release,
            data_version=row.data_version,
            released_at=row.released_at,
            breaks_compatibility=row.breaks_compatibility,
        )

    async def data_version_for(self, version_label: str) -> int | None:
        """Return the data version, or None for an invalid label, unknown release, or missing value."""
        try:
            version = MinecraftVersion.parse(version_label)
        except InvalidVersionError:
            return None

        statement = select(Version.data_version).where(
            Version.edition == version.edition,
            func.lower(Version.label) == version.number.lower(),
        )
        session = self._active_session()
        return await session.scalar(statement)

    async def label_for_data_version(self, data_version: int) -> str | None:
        """Return the earliest matching catalogue release, or None if no release matches.

        Multiple releases can share a data version. Catalogue order breaks the tie.
        """
        statement = select(Version).where(Version.data_version == data_version).order_by(Version.sort_order).limit(1)
        session = self._active_session()
        version = await session.scalar(statement)
        if version is None:
            return None
        return version.name
