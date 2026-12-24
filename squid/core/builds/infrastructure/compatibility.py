"""Persist release reports and refresh the derived build compatibility."""

from collections.abc import Callable
from uuid import uuid4

from sqlalchemy import (
    case,
    func,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from squid.core.builds.application.tags import validate_tag_editions
from squid.core.builds.domain.compatibility import BuildEditions, PendingVersionResults, VersionResultStatus
from squid.core.builds.domain.release_claims import BuildCompatibility
from squid.core.builds.errors import BuildNotFoundError, InvalidBuildError
from squid.core.builds.models import (
    Build,
    BuildCompatibleVersion,
    BuildVersionReport,
)
from squid.core.pagination import Page, PageSelector
from squid.core.persistence.paging import KeysetOrder
from squid.core.tags.models import (
    TagAssignment,
    TagDefinition,
)
from squid.core.versions.models import Version


class PostgresVersionReportRepository:
    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session

    async def report(self, build_id: int, version: str, *, compatible: bool, account_id: int, confirmed: bool) -> None:
        session = self._active_session()
        await session.execute(
            select(func.pg_advisory_xact_lock_shared(func.hashtextextended("build compatibility", 0)))
        )
        present = await session.scalar(select(Build.id).where(Build.id == build_id).with_for_update())
        if present is None:
            raise BuildNotFoundError(build_id)
        (release,) = await load_versions(session, [version])
        outcome = "attested" if compatible else "incompatible"
        if not confirmed:
            query = pg_insert(BuildVersionReport).values(
                build_id=build_id,
                version_id=release.id,
                outcome=outcome,
                account_id=account_id,
                status=VersionResultStatus.PENDING,
            )
            await session.execute(
                query.on_conflict_do_update(
                    index_elements=["build_id", "version_id", "account_id"],
                    index_where=text("status = 'pending'"),
                    set_={"outcome": outcome, "reported_at": func.now()},
                )
            )
            return
        session.add(
            BuildVersionReport(build_id=build_id, version_id=release.id, outcome=outcome, account_id=account_id)
        )
        await session.flush()
        await refresh_compatibility(session, build_id)

    async def list_pending(
        self, build_id: int | None, offset: int = 0, limit: int | None = None
    ) -> list[PendingVersionResults]:
        """Tally unconfirmed results per build and release, oldest first."""
        works = func.count().filter(BuildVersionReport.outcome == "attested")
        query = (
            select(BuildVersionReport.build_id, Version, works, func.count() - works)
            .join(Version, BuildVersionReport.version_id == Version.id)
            .where(BuildVersionReport.status == VersionResultStatus.PENDING)
            .group_by(BuildVersionReport.build_id, Version.id)
            .order_by(func.min(BuildVersionReport.id))
            .offset(offset)
            .limit(limit)
        )
        if build_id is not None:
            query = query.where(BuildVersionReport.build_id == build_id)
        rows = await self._active_session().execute(query)
        return [PendingVersionResults(build, version.name, works, fails) for build, version, works, fails in rows]

    async def page_pending(self, selector: PageSelector, page_size: int) -> Page[PendingVersionResults]:
        report = BuildVersionReport
        groups = (
            select(
                report.build_id,
                report.version_id,
                func.min(report.id).label("oldest"),
                func.count().filter(report.outcome == "attested").label("works"),
                func.count().filter(report.outcome != "attested").label("fails"),
            )
            .where(report.status == VersionResultStatus.PENDING)
            .group_by(report.build_id, report.version_id)
            .subquery()
        )
        session = self._active_session()
        total = await session.scalar(select(func.count()).select_from(groups))
        key = groups.c.oldest
        page = await KeysetOrder("versions_oldest", key, key, descending=False).page(
            session,
            select(groups.c.build_id, Version, groups.c.works, groups.c.fails).join(
                Version, groups.c.version_id == Version.id
            ),
            selector,
            page_size=page_size,
            total=total or 0,
        )
        items = tuple(PendingVersionResults(b, v.name, w, f) for b, v, w, f in page.items)
        return Page(items, page.total, page.next, page.prev)

    async def settle_reports(
        self, build_id: int, version: str, *, compatible: bool | None, reviewer_id: int
    ) -> list[int | None]:
        """Confirm the pending results that say `compatible`, reject the rest, and return their reporters.

        None rejects every pending result. A reporter is None once their account is deleted.
        """
        session = self._active_session()
        await session.execute(
            select(func.pg_advisory_xact_lock_shared(func.hashtextextended("build compatibility", 0)))
        )
        (release,) = await load_versions(session, [version])
        agrees = BuildVersionReport.outcome == ("attested" if compatible else "incompatible")
        status = (
            VersionResultStatus.REJECTED
            if compatible is None
            else case((agrees, VersionResultStatus.CONFIRMED.value), else_=VersionResultStatus.REJECTED.value)
        )
        settled = await session.execute(
            update(BuildVersionReport)
            .where(
                BuildVersionReport.build_id == build_id,
                BuildVersionReport.version_id == release.id,
                BuildVersionReport.status == VersionResultStatus.PENDING,
            )
            .values(
                status=status,
                reviewer_id=reviewer_id,
                settlement_id=uuid4(),
                settled_at=func.now(),
                settlement="dismissed" if compatible is None else "compatible" if compatible else "incompatible",
            )
            .returning(BuildVersionReport.account_id)
            .execution_options(synchronize_session=False)
        )
        reporters = list(settled.scalars())
        await refresh_compatibility(session, build_id)
        return reporters


async def refresh_compatibility(session: AsyncSession, build_id: int) -> None:
    await session.execute(select(func.refresh_build_compatibility(build_id)))
    await _validate_tag_editions(session, build_id)


async def _validate_tag_editions(session: AsyncSession, build_id: int) -> None:
    scoped = (
        await session.scalars(
            select(TagDefinition)
            .join(TagAssignment, TagAssignment.tag_id == TagDefinition.id)
            .where(TagAssignment.build_id == build_id, TagDefinition.edition.is_not(None))
            .order_by(TagDefinition.id)
        )
    ).all()
    if scoped:
        spec, declaration = (
            await session.execute(select(Build.version_spec, Build.release_declaration).where(Build.id == build_id))
        ).one()
        if declaration is not None:
            selected = BuildCompatibility.from_json(declaration)
            validate_tag_editions(scoped, BuildEditions(entry.edition for entry in selected.editions))
            return
        editions = await session.scalars(
            select(Version.edition)
            .join(BuildCompatibleVersion, BuildCompatibleVersion.version_id == Version.id)
            .where(BuildCompatibleVersion.build_id == build_id)
            .distinct()
        )
        validate_tag_editions(scoped, BuildEditions.from_compatibility(spec, editions))


async def load_versions(session: AsyncSession, version_strings: list[str]) -> list[Version]:
    """Resolve canonical version names, raising InvalidBuildError for unknown names."""
    qvn = func.get_quantified_version_names().table_valued("id", "quantified_name").alias("qvn")

    requested = set(version_strings)
    if not requested:
        return []
    # Fetch names and ORM entities together; a tiny set difference gives a
    # useful missing-name error without a second query or an input relation.
    stmt = (
        select(Version, qvn.c.quantified_name)
        .join(qvn, qvn.c.id == Version.id)
        .where(qvn.c.quantified_name.in_(requested))
    )
    matches = (await session.execute(stmt)).all()
    missing = sorted(requested - {name for _, name in matches})
    if missing:
        msg = f"Unknown canonical Minecraft versions: {missing}"
        raise InvalidBuildError(msg, context={"versions": missing})
    return list({version.id: version for version, _ in matches}.values())
