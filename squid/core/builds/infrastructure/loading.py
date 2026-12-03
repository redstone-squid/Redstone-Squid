"""Batch loading of creator, version, and source-message details for builds."""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from pydantic import TypeAdapter
from sqlalchemy import and_, case, func, literal, null, select, text
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from squid.core.accounts.domain import IdentityProvider
from squid.core.accounts.infrastructure.attribution import attributed_credits
from squid.core.accounts.models import Account, AccountIdentity, AccountProfile
from squid.core.builds.domain import BuildCategory, BuildStatus, Credit
from squid.core.builds.domain.compatibility import VersionCompatibility
from squid.core.builds.domain.credits import CreditRole
from squid.core.builds.domain.models import PublicBuildPreview
from squid.core.builds.models import (
    BUILD_CLASS_BY_CATEGORY,
    Build,
    BuildCompatibleVersion,
    BuildCredit,
    BuildSourceMessage,
    BuildVersion,
    BuildVersionReport,
)
from squid.core.errors import DataIntegrityError
from squid.core.media.application.build_media import PublishedMediaItem
from squid.core.media.domain.models import VIDEO_CONTENT_TYPES
from squid.core.messages.domain import MessageRef
from squid.core.messages.models import Message
from squid.core.records.domain import RecordCriterion
from squid.core.records.domain.build_records import BuildRecord, BuildRecords
from squid.core.records.domain.categories import CategoryIdentity
from squid.core.records.domain.frontier import FrontierPeriod, FrontierPoint
from squid.core.records.models import (
    Record,
    RecordDefinition,
    RecordHolder,
    RecordHolderHistory,
    RecordResult,
    RecordTiedBuild,
)
from squid.core.sponsors import PublicSponsor
from squid.core.tags.domain import TagSemanticKind
from squid.core.versions.domain import ReleaseCatalogue
from squid.core.versions.models import Version

_FRONTIER_POINTS = TypeAdapter(tuple[FrontierPoint, ...])
_FRONTIER_HISTORY = TypeAdapter(tuple[FrontierPeriod, ...])


@dataclass(frozen=True, slots=True)
class _CrossContextValues:
    """Creator, account, version, and source-message details indexed for a batch of builds."""

    credits: Mapping[int, list[Credit]]
    credited_creator_accounts: Mapping[int, set[int]]
    submitter_discord_ids: Mapping[int, int]
    versions: Mapping[int, list[str]]
    compatibility: Mapping[int, list[VersionCompatibility]]
    catalogue: ReleaseCatalogue
    source_messages: Mapping[int, list[MessageRef]]
    source_message_contents: Mapping[int, str | None]


class BuildLoader:
    """Enrich loaded builds with facts owned by other contexts."""

    def __init__(self, media_base_url: str | None = None) -> None:
        self.media_base_url = media_base_url.rstrip("/") if media_base_url else None

    async def retained_previews(self, session: AsyncSession, build_ids: Sequence[int]) -> dict[int, PublicBuildPreview]:
        if not self.media_base_url or not build_ids:
            return {}
        rows = await session.execute(
            text("""
            SELECT build_id, upload_id, content_type, width, height, preview_ready FROM build_retained_previews
            WHERE build_id = ANY(CAST(:ids AS bigint[]))
        """),
            {"ids": list(build_ids)},
        )
        previews: dict[int, PublicBuildPreview] = {}
        for row in rows:
            item = PublishedMediaItem.retained(
                self.media_base_url,
                row.build_id,
                row.upload_id,
                kind="video" if row.content_type in VIDEO_CONTENT_TYPES else "image",
                width=row.width,
                height=row.height,
                preview_ready=row.preview_ready,
            )
            if (preview := item.as_preview()) is not None:
                previews[row.build_id] = preview
        return previews

    @staticmethod
    def credit_rows(build_ids: Sequence[int]):
        """Resolve each credit to its current account and public creator identifier."""
        linked = func.build_credit_accounts().table_valued("build_id", "position", "account_id")
        public = attributed_credits()
        public_id = (
            select(Account.public_account_id)
            .join(public, Account.id == public.c.account_id)
            .where(public.c.build_id == BuildCredit.build_id, public.c.position == BuildCredit.position)
            .order_by(Account.id)
            .limit(1)
            .correlate(BuildCredit)
            .scalar_subquery()
        )
        return (
            select(BuildCredit, linked.c.account_id, public_id)
            .outerjoin(
                linked,
                and_(linked.c.build_id == BuildCredit.build_id, linked.c.position == BuildCredit.position),
            )
            .where(BuildCredit.build_id.in_(build_ids))
            .order_by(BuildCredit.build_id, BuildCredit.position)
        )

    @staticmethod
    async def records(session: AsyncSession, build_ids: Sequence[int]) -> dict[int, BuildRecords]:
        """Collect current holdings, ties, and former holdings for a page of builds.

        A retired record stays among a former holder's records, marked retired.
        """
        if not build_ids:
            return {}
        unknown_date = null().cast(RecordHolderHistory.held_until.type)
        current = (
            select(
                RecordHolder.build_id,
                RecordResult.record_id,
                RecordHolder.completion_at.label("since"),
                literal("held").label("standing"),
                unknown_date.label("until"),
            )
            .join(RecordResult, RecordResult.id == RecordHolder.result_id)
            .where(RecordHolder.build_id.in_(build_ids))
        )
        intervals = select(
            RecordHolderHistory.build_id,
            RecordHolderHistory.record_id,
            RecordHolderHistory.held_from,
            literal("former"),
            RecordHolderHistory.held_until,
        ).where(RecordHolderHistory.build_id.in_(build_ids))
        tied = (
            select(RecordTiedBuild.build_id, RecordResult.record_id, unknown_date, literal("tied"), unknown_date)
            .join(RecordResult, RecordResult.id == RecordTiedBuild.result_id)
            .where(RecordTiedBuild.build_id.in_(build_ids))
        )
        holdings = current.union_all(intervals, tied).subquery()
        build_id, record_id, since, standing, until = holdings.c
        # A build can hold one record under several definitions; name it by the newest.
        rows = await session.execute(
            select(
                build_id,
                RecordDefinition,
                Record.criterion,
                Record.category_key,
                Version,
                Record.retired_at.is_not(None),
                func.max(since),
                func.array_agg(standing.distinct()),
                func.max(until),
            )
            .select_from(holdings)
            .join(Record, Record.id == record_id)
            .join(RecordDefinition, RecordDefinition.id == RecordDefinition.latest_id(Record.id))
            .outerjoin(Version, Version.id == Record.version_id)
            .group_by(build_id, Record.id, RecordDefinition.id, Version.id)
            .order_by(RecordDefinition.inline_name, Record.id)
        )
        records = rows.all()
        frontiers = {row[1].record_id for row in records if row[2] is RecordCriterion.FRONTIER}
        points: dict[tuple[int, int], list[FrontierPoint]] = defaultdict(list)
        periods: dict[tuple[int, int], list[FrontierPeriod]] = defaultdict(list)
        if frontiers:
            # Fetch each frontier once even if several builds on the page hold it.
            frontier_rows = await session.execute(
                select(Record.id, RecordResult.frontier["standings"]["points"], Record.frontier_history)
                .outerjoin(RecordResult, RecordResult.record_id == Record.id)
                .where(Record.id.in_(frontiers))
            )
            requested = set(build_ids)
            for record_id, current_points, history in frontier_rows:
                for point in _FRONTIER_POINTS.validate_python(current_points or ()):
                    for identifier in requested.intersection((*point.holder_ids, *point.tied_ids)):
                        points[record_id, identifier].append(point)
                for period in _FRONTIER_HISTORY.validate_python(history or ()):
                    for identifier in requested.intersection(period.holder_ids):
                        periods[record_id, identifier].append(period)
        held_records: dict[int, list[BuildRecord]] = defaultdict(list)
        former_records: dict[int, list[BuildRecord]] = defaultdict(list)
        tied_records: dict[int, list[BuildRecord]] = defaultdict(list)
        for identifier, definition, criterion, category_key, version, retired, start, standings, end in records:
            is_held = "held" in standings
            key = definition.record_id, identifier
            record = BuildRecord(
                definition.record_id,
                definition.name_for_category(category_key, criterion),
                criterion,
                start.to_stdlib() if start else None,
                CategoryIdentity.edition_from_key(category_key),
                version_id=version.id if version else None,
                release=version.name if version else None,
                retired=bool(retired),
                until=end.to_stdlib() if end and not is_held else None,
                frontier_points=tuple(points.get(key, ())),
                frontier_history=tuple(periods.get(key, ())),
            )
            if is_held:
                held_records[identifier].append(record)
            elif "former" in standings:
                former_records[identifier].append(record)
            if "tied" in standings:
                tied_records[identifier].append(replace(record, since=None, until=None))
        return {
            identifier: BuildRecords(
                tuple(held_records[identifier]), tuple(former_records[identifier]), tuple(tied_records[identifier])
            )
            for identifier in held_records.keys() | former_records.keys() | tied_records.keys()
        }

    async def load(self, session: AsyncSession, sql_build: Build) -> Build:
        mapped = await self.load_many(session, [sql_build])
        return mapped[0]

    async def load_many(self, session: AsyncSession, sql_builds: Sequence[Build]) -> list[Build]:
        """Populate related facts in place and return builds in the supplied order.

        Cross-context queries are batched for the page. Tags and links must already be
        loaded; this loader does not fetch them.
        """
        if not sql_builds:
            return []
        values = await self._load_cross_context(session, sql_builds)
        approved = [build.id for build in sql_builds if build.submission_status is BuildStatus.APPROVED]
        records = await self.records(session, approved)
        previews = await self.retained_previews(session, approved)
        for build in sql_builds:
            build.retained_preview = previews.get(build.id)
            build.published_records = records.get(build.id, BuildRecords())
        return [self._populate(sql_build, values) for sql_build in sql_builds]

    @staticmethod
    async def release_catalogue(session: AsyncSession) -> ReleaseCatalogue:
        return ReleaseCatalogue(version.release for version in await session.scalars(select(Version)))

    @staticmethod
    async def _load_cross_context(session: AsyncSession, sql_builds: Sequence[Build]) -> _CrossContextValues:
        build_ids = [sql_build.id for sql_build in sql_builds]
        account_ids = {
            sql_build.submitter_account_id
            for sql_build in sql_builds
            # The database requires an account, but an unsaved build may not have one yet.
            if sql_build.submitter_account_id is not None  # pyright: ignore[reportUnnecessaryComparison]
        }

        credits: dict[int, list[Credit]] = {build_id: [] for build_id in build_ids}
        creator_accounts: dict[int, set[int]] = {build_id: set() for build_id in build_ids}
        results = (await session.execute(BuildLoader.credit_rows(build_ids))).all()
        proposals = {row.proposed_account_id for row, _, _ in results if row.proposed_account_id is not None}
        proposed = (
            dict(
                (await session.execute(select(Account.id, Account.public_account_id).where(Account.id.in_(proposals))))
                .tuples()
                .all()
            )
            if proposals
            else {}
        )
        for row, linked_account, public_account_id in results:
            credits[row.build_id].append(
                replace(
                    row.to_credit(public_account_id),
                    proposed_account_id=proposed.get(row.proposed_account_id)
                    if row.proposed_account_id is not None
                    else None,
                )
            )
            if row.role is CreditRole.CREATOR and linked_account is not None:
                creator_accounts[row.build_id].add(linked_account)

        submitter_discord_ids: dict[int, int] = {}
        if account_ids:
            for account_id, subject in await session.execute(
                select(AccountIdentity.account_id, AccountIdentity.subject).where(
                    AccountIdentity.account_id.in_(account_ids),
                    AccountIdentity.provider == IdentityProvider.DISCORD,
                )
            ):
                submitter_discord_ids[account_id] = int(subject)

        versions: dict[int, list[str]] = {build_id: [] for build_id in build_ids}
        for build_id, version in await session.execute(
            select(BuildVersion.build_id, Version)
            .join(Version, BuildVersion.version_id == Version.id)
            .where(BuildVersion.build_id.in_(build_ids))
        ):
            versions[build_id].append(version.name)

        compatibility: dict[int, list[VersionCompatibility]] = defaultdict(list)
        basis = aliased(Version)
        for build_id, version, origin, source, at, name, server in await session.execute(
            select(
                BuildCompatibleVersion.build_id,
                Version,
                BuildCompatibleVersion.origin,
                basis,
                BuildVersionReport.reported_at,
                AccountProfile.display_name,
                BuildVersionReport.server_key,
            )
            .join(Version, BuildCompatibleVersion.version_id == Version.id)
            .join(basis, BuildCompatibleVersion.basis_version_id == basis.id)
            .outerjoin(BuildVersionReport, BuildCompatibleVersion.report_id == BuildVersionReport.id)
            .outerjoin(
                AccountProfile,
                (AccountProfile.account_id == BuildVersionReport.account_id) & AccountProfile.hidden.is_not(True),
            )
            .where(BuildCompatibleVersion.build_id.in_(build_ids))
            .order_by(Version.edition, Version.major_version, Version.minor_version, Version.patch_number)
        ):
            compatibility[build_id].append(
                VersionCompatibility(
                    version.name, origin, source.name, at.to_stdlib() if at is not None else None, name, server
                )
            )

        # Compatibility failures and server-only reports have no positive projection.
        scope = case((BuildVersionReport.server_only, BuildVersionReport.server_key), else_=None)
        latest = (
            select(BuildVersionReport.id)
            .ext(distinct_on(BuildVersionReport.build_id, BuildVersionReport.version_id, scope))
            .where(BuildVersionReport.build_id.in_(build_ids))
            .order_by(BuildVersionReport.build_id, BuildVersionReport.version_id, scope, BuildVersionReport.id.desc())
        )
        for report, version, name in await session.execute(
            select(BuildVersionReport, Version, AccountProfile.display_name)
            .join(Version, BuildVersionReport.version_id == Version.id)
            .outerjoin(
                AccountProfile,
                (AccountProfile.account_id == BuildVersionReport.account_id) & AccountProfile.hidden.is_not(True),
            )
            .where(
                BuildVersionReport.id.in_(latest),
                (BuildVersionReport.outcome == "incompatible") | BuildVersionReport.server_only,
            )
            .order_by(Version.edition, Version.major_version, Version.minor_version, Version.patch_number)
        ):
            compatibility[report.build_id].append(
                VersionCompatibility(
                    version.name,
                    report.outcome,
                    None,
                    report.reported_at.to_stdlib(),
                    name,
                    report.server_key,
                    report.server_only,
                )
            )

        # Join source links to messages so the whole page needs one origin query.
        source_messages: dict[int, list[MessageRef]] = {build_id: [] for build_id in build_ids}
        source_message_contents: dict[int, str | None] = {}
        for build_id, message_id, channel_id, guild_id, content in await session.execute(
            select(
                BuildSourceMessage.build_id,
                Message.id,
                Message.channel_id,
                Message.guild_id,
                case((Message.deleted_at.is_(None), Message.content)),
            )
            .join(Message, BuildSourceMessage.message_id == Message.id)
            .where(BuildSourceMessage.build_id.in_(build_ids))
            .order_by(BuildSourceMessage.build_id, BuildSourceMessage.position)
        ):
            source_messages[build_id].append(MessageRef(message_id, channel_id=channel_id, guild_id=guild_id))

            if channel_id is not None and guild_id is not None:
                source_message_contents.setdefault(build_id, content)

        return _CrossContextValues(
            credits,
            creator_accounts,
            submitter_discord_ids,
            versions,
            compatibility,
            await BuildLoader.release_catalogue(session),
            source_messages,
            source_message_contents,
        )

    @staticmethod
    def _populate(sql_build: Build, values: _CrossContextValues) -> Build:
        category = BuildCategory(sql_build.category)
        if not isinstance(sql_build, BUILD_CLASS_BY_CATEGORY[category]):
            msg = f"Unsupported persisted build category: {sql_build.category}."
            raise TypeError(msg)

        submitter_discord_id = (
            None
            # See `_load_cross_context`: NOT NULL in the database, but None on an unflushed instance.
            if sql_build.submitter_account_id is None  # pyright: ignore[reportUnnecessaryComparison]
            else values.submitter_discord_ids.get(sql_build.submitter_account_id)
        )
        source_messages = tuple(values.source_messages.get(sql_build.id, ()))

        tags = list(sql_build.tags)
        restrictions = [
            assignment.definition
            for assignment in tags
            if assignment.definition.semantic_kind is TagSemanticKind.RESTRICTION
        ]
        patterns = [
            assignment.definition.display_name
            for assignment in tags
            if assignment.definition.semantic_kind is TagSemanticKind.PATTERN
        ]
        sql_build.versions = list(values.versions.get(sql_build.id, ()))
        sql_build.compatibility_evidence = tuple(values.compatibility.get(sql_build.id, ()))
        sql_build.release_catalogue = values.catalogue
        sql_build.effective_version_names = [
            item.version
            for item in sql_build.compatibility_evidence
            if item.origin != "incompatible" and not item.server_only
        ]
        sql_build.patterns = patterns
        sql_build.wiring_placement_restrictions = [
            r.display_name for r in restrictions if r.restriction_type == "wiring-placement"
        ]
        sql_build.animated_restrictions = [r.display_name for r in restrictions if r.restriction_type == "animated"]
        sql_build.component_restrictions = [r.display_name for r in restrictions if r.restriction_type == "component"]
        sql_build.miscellaneous_restrictions = [
            r.display_name for r in restrictions if r.restriction_type == "miscellaneous"
        ]
        sql_build.credits = list(values.credits.get(sql_build.id, ()))
        sql_build.credited_creator_account_ids = frozenset(values.credited_creator_accounts.get(sql_build.id, ()))
        sql_build.submitter_discord_id = submitter_discord_id
        # These facts are immutable to callers; loading supplies their initial values.
        object.__setattr__(sql_build, "__frozen_source_messages", source_messages)
        sql_build.source_message_content = values.source_message_contents.get(sql_build.id)
        object.__setattr__(sql_build, "__frozen_sponsor", _sponsor(sql_build))
        return sql_build


def _sponsor(build: Build) -> PublicSponsor | None:
    values = (
        build.sponsor_display_name,
        build.sponsor_address,
        build.sponsor_description,
        build.sponsor_website_url,
    )
    if build.sponsor_installation_id is None:
        if any(value is not None for value in values):
            msg = "A persisted build has sponsor metadata without its installation ID."
            raise DataIntegrityError(msg)
        return None
    try:
        return PublicSponsor(
            installation_id=build.sponsor_installation_id,
            display_name=build.sponsor_display_name,
            address=build.sponsor_address,
            description=build.sponsor_description,
            website_url=build.sponsor_website_url,
        )
    except ValueError as error:
        msg = "A persisted build has invalid public sponsor metadata."
        raise DataIntegrityError(msg) from error
