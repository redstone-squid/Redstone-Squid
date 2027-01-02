"""Load and persist builds, their relationships, and source-message details."""

import logging
import uuid
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import replace
from itertools import batched
from typing import Any, cast

from sqlalchemy import (
    Table,
    delete,
    func,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy.orm.attributes import flag_modified, set_committed_value
from sqlalchemy.orm.exc import StaleDataError
from whenever import Instant

from squid.core.accounts.models import Account
from squid.core.builds.application.queries import (
    BuildAccess,
)
from squid.core.builds.domain import (
    BuildStatus,
    Credit,
    Info,
)
from squid.core.builds.domain.credits import CreditedName, NoOne, ProviderIdentity
from squid.core.builds.domain.events import BuildEdited
from squid.core.builds.errors import BuildRevisionMismatchError, InvalidBuildError
from squid.core.builds.history import BuildEditActor, BuildEditContext, HistoryOperation
from squid.core.builds.infrastructure.compatibility import load_versions, refresh_compatibility
from squid.core.builds.infrastructure.edit_scope import build_edit_scope
from squid.core.builds.infrastructure.loading import BuildLoader
from squid.core.builds.infrastructure.measured_tags import MeasuredTags
from squid.core.builds.infrastructure.queries import load_build_access
from squid.core.builds.models import (
    Build,
    BuildCompatibleVersion,
    BuildCredit,
    BuildSourceMessage,
    BuildVersion,
    BuildVersionReport,
    Door,
    Entrance,
    FlyingMachine,
)
from squid.core.creators.domain.names import fold_creator_name
from squid.core.creators.domain.suggestions import SuggestionStatus
from squid.core.creators.infrastructure.attribution import creator_public_ids
from squid.core.creators.models import Creator, CreatorSuggestion, CreditedNameEntry
from squid.core.errors import InvalidStateError, PersistenceError
from squid.core.events.infrastructure.repository import publish_domain_event
from squid.core.messages.domain import MessageSnapshot, snowflake_timestamp_ms
from squid.core.messages.models import Message
from squid.core.schematics.models import BuildSchematic
from squid.core.settings.infrastructure.repository import ensure_server_settings
from squid.core.submissions.domain.build_edit import DraftFileEdit
from squid.core.submissions.infrastructure.edit_files import BuildFileEditor
from squid.core.tags.infrastructure.community import publish_community_tags
from squid.core.tags.infrastructure.loading import assignment_display_options, definition_display_options
from squid.core.tags.models import (
    TagAssignment,
    TagDefinition,
    UnitDefinition,
)
from squid.core.versions.domain import ReleaseCatalogue
from squid.core.versions.models import Version

logger = logging.getLogger(__name__)


def _write_load_options() -> tuple[Any, ...]:
    """Load every relationship that _setup_relationships replaces during an update."""
    return (
        selectinload(Build.tags).options(*assignment_display_options()),
        selectinload(Build.unresolved_tags),
        selectinload(Build.links),
        selectinload(Build.catalogue_entries),
        selectinload(FlyingMachine.mode_rows),
        selectinload(Build.build_credits),
        selectinload(Build.build_versions),
    )


class PostgresBuildRepository:
    """Load and save build entities within the caller's transaction."""

    __slots__ = ("_active_session", "_loader")

    def __init__(self, active_session: Callable[[], AsyncSession], *, media_base_url: str | None = None) -> None:
        self._active_session = active_session
        self._loader = BuildLoader(media_base_url)

    async def apply_files(self, build: Build, files: DraftFileEdit, author_account_id: int) -> None:
        await BuildFileEditor(self._active_session).apply(build, files, author_account_id)

    async def has_schematic(self, build_id: int, *, without: Sequence[int] = ()) -> bool:
        statement = select(BuildSchematic.id).where(
            BuildSchematic.build_id == build_id, BuildSchematic.id.not_in(without)
        )
        return await self._active_session().scalar(statement.limit(1)) is not None

    async def get(self, build_id: int, *, approved_only: bool = False) -> Build | None:
        """Load a build and its related display facts, or return None if missing."""
        session = self._active_session()
        statement = select(Build).where(Build.id == build_id).options(*BuildLoader.load_options())
        if approved_only:
            statement = statement.where(Build.submission_status == BuildStatus.APPROVED)
        result = await session.execute(statement)
        build = result.unique().scalar_one_or_none()
        if build is None:
            return None
        return await self._loader.load(session, build)

    async def get_for_update(self, build_id: int) -> Build | None:
        """Load a build and hold its row lock until the caller's transaction ends."""
        session = self._active_session()
        await session.execute(
            select(func.pg_advisory_xact_lock_shared(func.hashtextextended("build compatibility", 0)))
        )
        row = await session.scalar(
            select(Build).where(Build.id == build_id).options(*BuildLoader.load_options()).with_for_update(of=Build.id)
        )
        return None if row is None else await self._loader.load(session, row)

    async def get_many(self, build_ids: Sequence[int]) -> list[Build]:
        """Load builds in requested order, repeating duplicate IDs and omitting missing rows."""
        if not build_ids:
            return []
        session = self._active_session()
        rows = (
            (await session.scalars(select(Build).where(Build.id.in_(build_ids)).options(*BuildLoader.load_options())))
            .unique()
            .all()
        )
        by_id = {build.id: build for build in await self._loader.load_many(session, rows)}
        return [by_id[build_id] for build_id in build_ids if build_id in by_id]

    async def get_by_source_submission_draft_id(self, draft_id: uuid.UUID) -> Build | None:
        """Load the build already created from a synchronized submission draft."""
        session = self._active_session()
        return await self._source(session, draft_id)

    async def _source(self, session: AsyncSession, draft_id: uuid.UUID) -> Build | None:
        """Read a source-draft build within a submission transaction."""
        sql_build = await session.scalar(
            select(Build).where(Build.source_submission_draft_id == draft_id).options(*BuildLoader.load_options())
        )
        if sql_build is None:
            return None
        return await self._loader.load(session, sql_build)

    async def next_attachment_review(self, after: int) -> int | None:
        return await self._active_session().scalar(
            select(Build.id)
            .where(
                Build.id > after,
                Build.submission_status == BuildStatus.APPROVED,
                func.jsonb_typeof(Build.extra_info["attachment_failures"]) == "array",
                Build.extra_info["attachment_failures"][0].is_not(None),
            )
            .order_by(Build.id)
            .limit(1)
        )

    async def list_for_source_message(self, message_id: int) -> Sequence[BuildAccess]:
        """Return the builds linked to the message, in ascending ID order."""
        return await load_build_access(
            self._active_session(),
            select(Build.id)
            .join(BuildSourceMessage, BuildSourceMessage.build_id == Build.id)
            .where(BuildSourceMessage.message_id == message_id)
            .order_by(Build.id),
        )

    def editing(
        self,
        *,
        actor: BuildEditActor,
        source: str,
        operation: HistoryOperation = "edit",
        comment: str | None = None,
        correlation_kind: str | None = None,
        correlation_id: str | None = None,
    ) -> AbstractAsyncContextManager[None]:
        """Attribute every build mutation in this transaction, including other repositories.

        Open once before writing and commit inside or after the scope. Helpers use
        the existing scope; opening another scope in the transaction is rejected.
        """
        context = BuildEditContext.from_actor(
            actor,
            source=source,
            operation=operation,
            comment=comment,
            correlation_kind=correlation_kind,
            correlation_id=correlation_id,
        )
        return build_edit_scope(self._active_session(), context)

    async def save(self, build: Build) -> None:
        """Insert a new build or update an existing build in the caller's transaction.

        A None ID selects insertion. A supplied ID must already exist; this is not
        an upsert. Updates check the revision and reject changes to category,
        existing draft origin, or sponsor attribution.
        """
        build.edited_time = Instant.now()
        build.embedding = None

        session = self._active_session()
        # A release registered mid-save must see this build or vice versa.
        await session.execute(
            select(func.pg_advisory_xact_lock_shared(func.hashtextextended("build compatibility", 0)))
        )
        # ORM identity columns may still be None before flush.
        if build.id is None:  # pyright: ignore[reportUnnecessaryComparison]
            await self._insert(session, build)
            await session.flush()
        else:
            await self._update(session, build)
            await MeasuredTags(session).refresh(build.id)
            await publish_domain_event(session, BuildEdited(build.id, build.revision))
        await refresh_compatibility(session, build.id)

    async def change_category(self, current: Build, target: Build) -> int:
        """Replace a locked subtype in the active attributed build-edit transaction."""
        assert current.id == target.id and current.category is not target.category
        session = self._active_session()
        builds = cast(Table, Build.__table__)
        current_type = cast(Table, type(current).__table__)
        target_type = cast(Table, type(target).__table__)
        # Hold the subtype row against new FK references before taking the snapshot.
        await session.execute(
            select(current_type.c.build_id).where(current_type.c.build_id == current.id).with_for_update()
        )
        await session.execute(select(func.capture_build_edit(current.id)))
        revision = (
            await session.execute(
                update(builds)
                .where(Build.id == current.id, Build.revision == current.revision)
                .values(
                    category=target.category, revision=Build.revision + 1, edited_time=Instant.now(), embedding=None
                )
                .returning(Build.revision)
            )
        ).scalar_one_or_none()
        if revision is None:
            raise BuildRevisionMismatchError(current.id, expected=current.revision)
        # The deferred subtype constraint permits the short interval while the
        # parent has its new discriminator but still has the old subtype row.
        # Delete through the highest subtype row so the door FK cascades.
        source = cast(Table, Entrance.__table__) if isinstance(current, Entrance) else current_type
        await session.execute(delete(source).where(source.c.build_id == current.id))
        tables = (cast(Table, Entrance.__table__), target_type) if isinstance(target, Door) else (target_type,)
        for table in tables:
            values = {
                column.key: current.id if column.key == "build_id" else getattr(target, column.key)
                for column in table.columns
            }
            await session.execute(table.insert().values(values))
        if isinstance(target, FlyingMachine):
            for row in target.mode_rows:
                row.build_id = current.id
            session.add_all(target.mode_rows)
            await session.flush()
        session.expunge(current)
        await publish_domain_event(session, BuildEdited(current.id, revision))
        return revision

    async def _insert(self, session: AsyncSession, build: Build) -> None:
        """Insert a prepared build within the caller's transaction, including its database events."""
        build_id = build.id
        if build_id is not None:  # pyright: ignore[reportUnnecessaryComparison]
            message = "Transactional insertion requires a new build."
            raise InvalidStateError(message)
        build.edited_time = Instant.now()
        submitter_account_id = await self._resolve_submitter_account_id(session, build)
        build.submitter_account_id = submitter_account_id
        build.submission_status = build.submission_status or BuildStatus.PENDING
        build.ai_generated = build.ai_generated or False
        build.display_name = _normalize_display_name(build.display_name)
        if build.source_messages:
            build.submission_time = Instant.from_timestamp(
                snowflake_timestamp_ms(build.source_messages[0].id), unit="millisecond"
            )
        else:
            build.submission_time = build.submission_time or build.edited_time
        if build.completion_at is None and not (build.completion_time or "").strip():
            build.completion_at = build.submission_time
        _set_sponsor_columns(build)
        # An empty list that was never assigned counts as not loaded after the flush.
        build.links = list(build.links)
        build.catalogue_entries = list(build.catalogue_entries)
        build.unresolved_tags = list(build.unresolved_tags)
        session.add(build)
        # Relationship lookups issue SELECTs. Delay autoflush until the build and
        # all its assignments are ready to be written together.
        with session.no_autoflush:
            await self._store_source_snapshots(build, session)
            await self._setup_relationships(build, session, build)
        await session.flush()
        await self._sync_source_messages(build, session, store_snapshots=False)
        if (attestation := build.compatibility_attestation) is not None:
            (version,) = await load_versions(session, [attestation.version])
            session.add(
                BuildVersionReport(
                    build_id=build.id,
                    version_id=version.id,
                    outcome="attested",
                    account_id=build.submitter_account_id,
                    server_key=attestation.server_key,
                    server_only=attestation.server_only,
                )
            )
            await session.flush()

    async def _update(self, session: AsyncSession, build: Build) -> None:
        """Update a prepared build and its events within the caller's transaction."""
        assert build.id is not None
        if build.submission_status is None:
            msg = "Submission status must be set for existing builds."
            raise InvalidStateError(msg, context={"build_id": build.id})
        if build.submitter_account_id is None:
            msg = "Submitter account ID must be set for existing builds."
            raise InvalidStateError(msg, context={"build_id": build.id})

        # Child-only edits must capture the old revision before the ORM advances the root.
        # Otherwise the deferred audit trigger advances it again after edit receipts are written.
        with session.no_autoflush:
            await session.execute(select(func.capture_build_edit(build.id)))

        statement = (
            select(Build).where(Build.id == build.id).options(*_write_load_options()).with_for_update(of=Build.id)
        )
        sql_build = (await session.execute(statement)).scalar_one()
        if sql_build.revision != build.revision:
            raise BuildRevisionMismatchError(
                build.id,
                expected=build.revision,
                current=sql_build.revision,
            )
        submitter_account_id = await self._resolve_submitter_account_id(session, build)
        if sql_build.category != build.category:
            msg = "A persisted build's category cannot be changed."
            raise InvalidBuildError(msg, context={"build_id": build.id})
        if (
            sql_build.source_submission_draft_id is not None
            and build.source_submission_draft_id != sql_build.source_submission_draft_id
        ):
            msg = "A build's source submission draft cannot be changed."
            raise InvalidStateError(msg, context={"build_id": build.id})
        _set_sponsor_columns(build, current=sql_build)
        build.submitter_account_id = submitter_account_id
        build.display_name = _normalize_display_name(build.display_name)
        build.ai_generated = build.ai_generated or False
        build.edited_time = build.edited_time or Instant.now()
        # A detached edit cannot change the repository lease or the creation timestamp.
        for name in ("locked_at", "lock_token", "lock_expires_at", "submission_time"):
            setattr(build, name, getattr(sql_build, name))
        try:
            with session.no_autoflush:
                previous_credits = tuple(sql_build.build_credits)
                sql_build = await session.merge(build)
                await self._setup_relationships(build, session, sql_build, previous_credits)
                # JSON edits are replacement writes, including nested edits made during preparation.
                sql_build.extra_info = cast(Info, dict(build.extra_info))
                flag_modified(sql_build, "extra_info")
                await self._sync_source_messages(build, session)
            await session.flush()
        except StaleDataError as error:
            raise BuildRevisionMismatchError(build.id, expected=build.revision) from error
        build.revision = sql_build.revision

    async def _resolve_submitter_account_id(self, session: AsyncSession, build: Build) -> int:
        """Require a supplied account ID that already exists."""
        if build.submitter_account_id is None:
            msg = "Submitter account ID must be set for new builds."
            raise InvalidStateError(msg, context={"resource": "build"})
        account_exists = await session.scalar(select(Account.id).where(Account.id == build.submitter_account_id))
        if account_exists is None:
            msg = "Submitter account does not exist."
            raise InvalidStateError(
                msg,
                context={"resource": "build", "submitter_account_id": build.submitter_account_id},
            )
        return build.submitter_account_id

    async def nominated_creators(self, credits: Iterable[Credit]) -> dict[uuid.UUID, int]:
        """Map the public IDs of the creators `credits` nominate to creator IDs.

        Raises:
            InvalidBuildError: If a nominated creator does not exist or hides their page.
        """
        proposed = {credit.proposed_creator_id for credit in credits if credit.proposed_creator_id is not None}
        if not proposed:
            return {}
        ids = creator_public_ids()
        rows = await self._active_session().execute(
            select(ids.c.public_id, Creator.id)
            .join(Creator, Creator.id == ids.c.creator_id)
            .where(ids.c.public_id.in_(proposed), ~Creator.hidden)
        )
        creators = {public_id: creator_id for public_id, creator_id in rows}
        if creators.keys() != proposed:
            msg = "A nominated profile is unavailable."
            raise InvalidBuildError(msg)
        return creators

    async def _setup_relationships(
        self, build: Build, session: AsyncSession, sql_build: Build, previous_credits: Sequence[BuildCredit] = ()
    ) -> None:
        """Rebuild creator, version, and tag relationships from the prepared build."""
        sql_build.build_versions = []
        aliases = await self._get_or_create_aliases(session, build.credits)
        creators = await self.nominated_creators(build.credits)
        by_id = {row.id: row for row in previous_credits}
        by_value: dict[Credit, list[BuildCredit]] = defaultdict(list)
        reserved = {credit.credit_id for credit in build.credits if credit.credit_id is not None}
        for row in reversed(previous_credits):
            if row.id not in reserved:
                by_value[row.to_credit()].append(row)

        rows = []
        for position, credit in enumerate(build.credits):
            if credit.credit_id is None:
                matches = by_value[replace(credit, proposed_creator_id=None, details=None)]
                row = matches.pop() if matches else BuildCredit(position=position, name=credit.name)
            else:
                existing = by_id.pop(credit.credit_id, None)
                if existing is None:
                    msg = "Unknown or repeated credit ID for this build."
                    raise InvalidBuildError(msg)
                row = existing
            row.position = position
            row.name = credit.name
            row.kind = credit.kind
            match credit.who:
                case ProviderIdentity(username=username, subject=subject):
                    row.username, row.subject = username, subject
                case CreditedName() | NoOne():
                    row.username = row.subject = None
            row.role = credit.role
            row.display_role = credit.display_role
            row.attribution = credit.attribution
            row.source_message_id = credit.source_message_id
            row.name_id = None if isinstance(credit.who, NoOne) else aliases[fold_creator_name(credit.name)]
            row.proposed_creator_id = creators[credit.proposed_creator_id] if credit.proposed_creator_id else None
            if build.submission_status is BuildStatus.APPROVED and row.proposed_creator_id is not None:
                # Only staff or an approved proposal can change a published build's credits.
                row.creator_id, row.creator_source = row.proposed_creator_id, "reviewed"
                row.proposed_creator_id = None
            rows.append(row)
        sql_build.build_credits = rows

        await self._setup_tag_assignments(build, session, sql_build)

        releases = {row.name: row for row in await session.scalars(select(Version))}
        declaration = build.version_spec
        conflicts = (
            (
                await session.scalars(
                    select(Version.edition + " " + Version.label)
                    .join(BuildCompatibleVersion, BuildCompatibleVersion.version_id == Version.id)
                    .where(
                        BuildCompatibleVersion.build_id == build.id,
                        BuildCompatibleVersion.origin == "attested",
                        Version.edition.not_in(declaration.edition_names),
                    )
                )
            ).all()
            if sql_build not in session.new
            else ()
        )
        if conflicts:
            message = (
                f"Resolve the confirmed compatibility result for {', '.join(conflicts)} before removing its edition."
            )
            raise InvalidBuildError(message)
        try:
            catalogue = ReleaseCatalogue(row.release for row in releases.values())
            build.version_spec = sql_build.version_spec = declaration.normalized(catalogue)
            build.versions = declaration.working_releases(catalogue, build.compatibility_evidence)
        except ValueError as error:
            raise InvalidBuildError(str(error)) from error
        sql_build.versions = build.versions
        sql_build.build_versions.extend(BuildVersion(version_id=releases[name].id) for name in build.versions)

    async def _setup_tag_assignments(
        self,
        build: Build,
        session: AsyncSession,
        sql_build: Build,
    ) -> None:
        """Rebuild assignments against current tag definitions.

        Tag names must already be resolved by apply_build_tags. Reject
        missing definitions and definitions whose value type changed during editing.
        """
        assignments = list(build.tags)
        added: list[TagDefinition] = []
        author = session.info.get("build_editor") or build.submitter_account_id
        if build.submission_status == BuildStatus.APPROVED and build.extra_info.get("new_community_tags"):
            added = await publish_community_tags(session, build, author)
            build.extra_info = build.extra_info.copy()
            build.extra_info.pop("new_community_tags")
        sql_build.tags = [TagAssignment(definition, created_by_account_id=author) for definition in added]
        if not assignments:
            return

        definitions = {
            definition.id: definition
            for definition in (
                await session.scalars(
                    select(TagDefinition)
                    .options(*definition_display_options())
                    .where(TagDefinition.id.in_({assignment.definition.id for assignment in assignments}))
                )
            ).all()
        }
        missing = sorted({assignment.definition.id for assignment in assignments} - definitions.keys())
        if missing:
            msg = f"Unknown tag definition IDs: {missing}"
            raise InvalidBuildError(msg, context={"build_id": build.id, "tag_ids": missing})

        requested = {item.display_unit for item in assignments if item.display_unit is not None}
        dimensions = {}
        if requested:
            rows = await session.execute(
                select(UnitDefinition.key, UnitDefinition.dimension).where(UnitDefinition.key.in_(requested))
            )
            dimensions = dict(rows.all())

        for assignment in assignments:
            definition = definitions[assignment.definition.id]
            if definition.value_type != assignment.definition.value_type:
                msg = f"Tag {definition.stable_key} value type changed while the build was being edited."
                raise InvalidBuildError(msg, context={"tag_id": definition.id})
            existing = assignment.build_id is not None  # pyright: ignore[reportUnnecessaryComparison]
            if not existing and (definition.withdrawn or definition.moderation_status != "approved"):
                msg = "This tag is no longer available."
                raise InvalidBuildError(msg)
            stored = TagAssignment(
                definition=definition,
                value=assignment.value,
                display_unit=(
                    assignment.display_unit
                    if assignment.display_unit is not None
                    and definition.canonical_unit_definition is not None
                    and dimensions.get(assignment.display_unit) == definition.canonical_unit_definition.dimension
                    else None
                ),
                display_order=assignment.display_order,
                evidence=assignment.evidence,
                origin=assignment.origin,
                created_by_account_id=assignment.created_by_account_id
                if existing
                else (
                    assignment.created_by_account_id or session.info.get("build_editor") or build.submitter_account_id
                ),
            )
            if existing:
                stored.created_at = assignment.created_at
                stored.definition_revision = assignment.definition_revision
                stored.inherited_from = assignment.inherited_from
            sql_build.tags.append(stored)

    @staticmethod
    async def _get_or_create_aliases(session: AsyncSession, credits: Sequence[Credit]) -> dict[str, int]:
        """Resolve distinct spellings together, inserting new names in a consistent lock order.

        A credit to no one has no spelling to share, so it gets no alias.
        """
        names = {fold_creator_name(credit.name): credit.name for credit in credits if not isinstance(credit.who, NoOne)}
        if not names:
            return {}
        lookup = select(CreditedNameEntry.normalized_name, CreditedNameEntry.id)
        aliases = dict((await session.execute(lookup.where(CreditedNameEntry.normalized_name.in_(names.keys())))).all())
        missing = names.keys() - aliases.keys()
        if missing:
            inserted = await session.execute(
                pg_insert(CreditedNameEntry)
                .values([{"name": names[key], "normalized_name": key} for key in sorted(missing)])
                .on_conflict_do_nothing(index_elements=[CreditedNameEntry.normalized_name])
                .returning(CreditedNameEntry.normalized_name, CreditedNameEntry.id)
            )
            aliases.update(inserted.all())
            # Concurrent inserts skipped by ON CONFLICT become visible on the next statement.
            if raced := missing - aliases.keys():
                aliases.update(
                    (await session.execute(lookup.where(CreditedNameEntry.normalized_name.in_(raced)))).all()
                )
        return aliases

    @staticmethod
    async def _store_source_snapshots(build: Build, session: AsyncSession) -> None:
        """Store evidence before inserting credits that reference its message IDs."""
        snapshots = [source for source in build.source_messages if isinstance(source, MessageSnapshot)]
        if not snapshots:
            return
        assert all(snapshot.author_id is not None for snapshot in snapshots), "A source message must record its author."
        await ensure_server_settings(session, (snapshot.guild_id for snapshot in snapshots))
        observed_at = Instant.now()
        for batch in batched(snapshots, 1000, strict=False):
            await session.execute(
                pg_insert(Message)
                .values(
                    [
                        {
                            "id": snapshot.id,
                            "guild_id": snapshot.guild_id,
                            "channel_id": snapshot.channel_id,
                            "author_id": snapshot.author_id,
                            "content": snapshot.content,
                            "created_at": snapshot.created_at,
                            "observed_at": observed_at,
                        }
                        for snapshot in batch
                    ]
                )
                .on_conflict_do_nothing(index_elements=[Message.id])
            )

    @staticmethod
    async def _sync_source_messages(build: Build, session: AsyncSession, *, store_snapshots: bool = True) -> None:
        """Replace the build's ordered links to its source messages.

        Snapshots, which a new build carries from its draft, are recorded first if
        the message is not stored yet. An existing row is left alone: it may hold a
        later edit or deletion, and other features read it too. Plain references must
        point at stored messages. Write here instead of through MessageService so the
        messages and the build's links commit together.
        """
        assert build.id is not None
        await session.execute(delete(BuildSourceMessage).where(BuildSourceMessage.build_id == build.id))
        if not build.source_messages:
            return

        if store_snapshots:
            await PostgresBuildRepository._store_source_snapshots(build, session)

        for batch in batched(enumerate(build.source_messages), 1000, strict=False):
            await session.execute(
                pg_insert(BuildSourceMessage).values(
                    [
                        {"build_id": build.id, "message_id": source.id, "position": position}
                        for position, source in batch
                    ]
                )
            )

    async def approve(self, build: Build) -> None:
        """Mark a persisted build approved, checking and advancing its revision."""
        if build.id is None:  # pyright: ignore[reportUnnecessaryComparison]
            msg = "Build ID is missing."
            raise InvalidStateError(msg, context={"operation": "approve"})

        await self._set_status(build, BuildStatus.APPROVED, operation="approve")

    async def reject(self, build: Build) -> None:
        """Mark a persisted build rejected, checking and advancing its revision."""
        if build.id is None:  # pyright: ignore[reportUnnecessaryComparison]
            msg = "Build ID is missing."
            raise InvalidStateError(msg, context={"operation": "reject"})

        await self._set_status(build, BuildStatus.REJECTED, operation="reject")

    async def lock_id(self, build_id: int) -> None:
        await self._active_session().scalar(select(Build.id).where(Build.id == build_id).with_for_update())

    async def set_status(self, build: Build, status: BuildStatus) -> None:
        """Write a review status, including PENDING when undoing a decision."""
        await self._set_status(build, status, operation="review")

    async def _set_status(self, build: Build, status: BuildStatus, *, operation: str) -> None:
        assert build.id is not None
        edited_time = Instant.now()
        session = self._active_session()
        additions = []
        if status == BuildStatus.APPROVED and build.extra_info.get("new_community_tags"):
            additions = await publish_community_tags(session, build, build.submitter_account_id)
        statement = (
            update(Build)
            .where(Build.id == build.id, Build.revision == build.revision)
            .values(
                submission_status=status,
                revision=Build.revision + 1,
                edited_time=edited_time,
            )
        )
        if status == BuildStatus.APPROVED and build.extra_info.get("new_community_tags"):
            info = build.extra_info.copy()
            info.pop("new_community_tags")
            statement = statement.values(extra_info=info)
        updated = (
            await session.execute(statement.returning(Build.submission_status, Build.revision, Build.edited_time))
        ).one_or_none()
        if updated is None:
            current_revision = await session.scalar(select(Build.revision).where(Build.id == build.id))
            if current_revision is not None:
                raise BuildRevisionMismatchError(build.id, expected=build.revision, current=current_revision)
            msg = f"Failed to {operation} submission in the database."
            raise PersistenceError(msg, context={"build_id": build.id, "operation": operation})
        if status is BuildStatus.APPROVED:
            for definition in additions:
                build.tags.append(TagAssignment(definition, created_by_account_id=build.submitter_account_id))
            await session.execute(
                update(BuildCredit)
                .where(BuildCredit.build_id == build.id, BuildCredit.proposed_creator_id.is_not(None))
                .values(creator_id=BuildCredit.proposed_creator_id, creator_source="reviewed", proposed_creator_id=None)
            )
        if status is BuildStatus.REJECTED:
            # People proposed only for this build go with it.
            await session.execute(
                update(CreatorSuggestion)
                .where(
                    CreatorSuggestion.build_id == build.id,
                    CreatorSuggestion.status == SuggestionStatus.PENDING,
                    CreatorSuggestion.creator_id.in_(select(Creator.id).where(Creator.provisional)),
                )
                .values(status=SuggestionStatus.REJECTED, resolved_at=Instant.now())
            )
            await session.execute(
                delete(Creator).where(
                    Creator.provisional,
                    Creator.id.in_(select(CreatorSuggestion.creator_id).where(CreatorSuggestion.build_id == build.id)),
                    ~select(CreatorSuggestion.id)
                    .where(
                        CreatorSuggestion.creator_id == Creator.id,
                        CreatorSuggestion.status == SuggestionStatus.PENDING,
                    )
                    .exists(),
                )
            )
        for name, value in zip(("submission_status", "revision", "edited_time"), updated, strict=True):
            set_committed_value(build, name, value)


def _normalize_display_name(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = value.strip()
    if not normalized:
        return None
    if len(normalized) > 120:
        msg = "Build display names cannot exceed 120 characters."
        raise InvalidBuildError(msg, context={"length": len(normalized)})
    return normalized


def _set_sponsor_columns(build: Build, *, current: Build | None = None) -> None:
    sponsor = build.sponsor
    values = (
        (None, None, None, None, None)
        if sponsor is None
        else (
            sponsor.installation_id,
            sponsor.display_name,
            sponsor.address,
            sponsor.description,
            sponsor.website_url,
        )
    )
    if current is not None and values != (
        current.sponsor_installation_id,
        current.sponsor_display_name,
        current.sponsor_address,
        current.sponsor_description,
        current.sponsor_website_url,
    ):
        msg = "A build's sponsor attribution cannot be changed."
        raise InvalidStateError(msg, context={"build_id": build.id})
    (
        build.sponsor_installation_id,
        build.sponsor_display_name,
        build.sponsor_address,
        build.sponsor_description,
        build.sponsor_website_url,
    ) = values
