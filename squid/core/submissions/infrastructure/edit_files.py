"""Freeze draft attachments for an edit and publish the reviewed selection."""

from collections.abc import Callable
from uuid import UUID

from sqlalchemy import delete, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession
from whenever import Instant

from squid.core.builds.infrastructure.measured_tags import MeasuredTags
from squid.core.builds.models import Build
from squid.core.errors import AuthorizationError, ValidationError
from squid.core.media.domain import MediaLimits
from squid.core.media.infrastructure.repository import PostgresMediaJobRepository
from squid.core.schematics.application.attachments import SchematicPublication
from squid.core.schematics.domain.flight import MAX_LAUNCHES
from squid.core.schematics.domain.models import SchematicLicense, SchematicVisibility
from squid.core.schematics.infrastructure.mapping import launches_from_json
from squid.core.schematics.infrastructure.preview_publisher import PostgresSchematicPreviewRepository
from squid.core.schematics.infrastructure.repository import PostgresSchematicRepository
from squid.core.schematics.infrastructure.wire import decode_analysis
from squid.core.schematics.models import BuildSchematic
from squid.core.submissions.application.artifact_readiness import assess_media
from squid.core.submissions.domain.build_edit import DraftFileEdit, EditFileSelection
from squid.core.submissions.domain.finalization import SubmissionSchematicVisibility
from squid.core.submissions.domain.schematics import DraftSchematicState
from squid.core.submissions.errors import DraftArtifactsChangedError
from squid.core.submissions.models.schematics import DraftSchematicLink, DraftSchematicSource


class BuildFileEditor:
    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session

    async def current_media(self, build_id: int) -> set[UUID]:
        return set(
            await self._active_session().scalars(
                text("SELECT upload_id FROM build_retained_media WHERE build_id = :build_id"), {"build_id": build_id}
            )
        )

    async def capture(
        self, draft_id: UUID, build_id: int, selection: EditFileSelection, *, author_account_id: int
    ) -> DraftFileEdit | None:
        """Freeze the draft's files and check the selection against the build's attachments.

        `author_account_id` proposes the edit; only someone who supplied a schematic or granted
        its current license may publish it under a new one.
        """
        session = self._active_session()
        jobs = await PostgresMediaJobRepository(self._active_session).list_for_draft(draft_id)
        media, issues = assess_media(draft_id, jobs, MediaLimits())
        rows = (
            await session.execute(
                select(DraftSchematicSource, DraftSchematicLink.is_primary)
                .join(DraftSchematicLink, DraftSchematicLink.source_id == DraftSchematicSource.id)
                .where(DraftSchematicLink.draft_id == draft_id, DraftSchematicLink.discarded.is_(False))
                .order_by(DraftSchematicSource.id)
            )
        ).all()
        primary = [source.id for source, chosen in rows if chosen]
        if (
            issues
            or any(source.state is not DraftSchematicState.READY for source, _ in rows)
            or len(primary) != (1 if rows else 0)
        ):
            raise DraftArtifactsChangedError
        if not (media or rows or selection != EditFileSelection(schematic_policy=selection.schematic_policy)):
            return None
        await self._check_changes(build_id, selection, author_account_id)
        current = await self.current_media(build_id)
        available = set(
            await session.scalars(
                select(BuildSchematic.id).where(
                    BuildSchematic.build_id == build_id,
                    BuildSchematic.visibility.in_(("public_view", "public_download")),
                    BuildSchematic.published_at.is_not(None),
                    BuildSchematic.withdrawn_at.is_(None),
                )
            )
        )
        if set(selection.remove_media) - current or set(selection.remove_schematics) - available:
            msg = "Select published attachments of this build to remove."
            raise ValidationError(msg)
        existing_hashes = set(
            await session.scalars(
                select(BuildSchematic.file_sha256).where(
                    BuildSchematic.build_id == build_id, BuildSchematic.id.not_in(selection.remove_schematics)
                )
            )
        )
        if any(source.sha256 in existing_hashes for source, _ in rows):
            msg = "The build already has one of the selected schematics."
            raise ValidationError(msg)
        return DraftFileEdit(
            draft_id, media, tuple(source.id for source, _ in rows), primary[0] if primary else None, selection
        )

    async def _check_changes(self, build_id: int, selection: EditFileSelection, author_account_id: int) -> None:
        repository = PostgresSchematicRepository(self._active_session)
        attachments = {row.id: row for row in await repository.list_for_build(build_id)}
        for changes in (selection.sharing, selection.launches):
            ids = {change.schematic_id for change in changes}
            if len(ids) != len(changes) or ids - attachments.keys() or ids & set(selection.remove_schematics):
                msg = "Choose each of this build's schematics at most once."
                raise ValidationError(msg)
        if any(len(change.launches) > MAX_LAUNCHES for change in selection.launches):
            msg = f"A flying machine can have at most {MAX_LAUNCHES} launches."
            raise ValidationError(msg)
        for change in selection.sharing:
            row = attachments[change.schematic_id]
            if change.policy.visibility is SubmissionSchematicVisibility.REVIEWER_ONLY:
                if not row.publication.is_public:
                    msg = "Only a public schematic can be withdrawn."
                    raise ValidationError(msg)
            elif not row.may_license(author_account_id):
                raise AuthorizationError

    async def apply(self, build: Build, files: DraftFileEdit, author_account_id: int) -> None:
        session = self._active_session()
        lost_primary = False
        if files.media or files.selection.remove_media:
            current = await self.current_media(build.id)
            await session.execute(
                update(Build)
                .where(Build.id == build.id)
                .values(retained_media_ids=sorted((current - set(files.selection.remove_media)) | set(files.media)))
            )
        if files.selection.remove_schematics:
            removing = BuildSchematic.id.in_(files.selection.remove_schematics) & (BuildSchematic.build_id == build.id)
            lost_primary = (
                await session.scalar(select(BuildSchematic.id).where(removing, BuildSchematic.is_primary)) is not None
            )
            if lost_primary:
                await PostgresSchematicPreviewRepository(self._active_session).featured_attachment_changed(build.id)
            await session.execute(delete(BuildSchematic).where(removing))
        now = Instant.now()
        for change in files.selection.sharing:
            # Withdrawing keeps the license on record: copies already downloaded stay under it.
            policy = change.policy
            values = (
                {"withdrawn_at": now}
                if policy.visibility is SubmissionSchematicVisibility.REVIEWER_ONLY
                else {
                    "visibility": SchematicVisibility(policy.visibility.value).value,
                    "license_code": policy.license.value if policy.license else None,
                    "rights_attested_at": now,
                    "rights_attested_by_account_id": author_account_id,
                    "published_at": now,
                    "withdrawn_at": None,
                }
            )
            await session.execute(
                update(BuildSchematic)
                .where(BuildSchematic.id == change.schematic_id, BuildSchematic.build_id == build.id)
                .values(**values)
            )
        repository = PostgresSchematicRepository(self._active_session)
        for launched in files.selection.launches:
            await repository.set_launches(build.id, launched.schematic_id, launched.launches)
        if lost_primary and files.primary is None:
            # The oldest schematic takes over, a public one before one only reviewers see.
            public = BuildSchematic.visibility.in_(
                ("public_view", "public_download")
            ) & BuildSchematic.withdrawn_at.is_(None)
            heir = (
                select(BuildSchematic.id)
                .where(BuildSchematic.build_id == build.id)
                .order_by(public.desc(), BuildSchematic.id)
                .limit(1)
            )
            await session.execute(
                update(BuildSchematic).where(BuildSchematic.id == heir.scalar_subquery()).values(is_primary=True)
            )
            await MeasuredTags(session).refresh(build.id)
        policy = files.selection.schematic_policy
        publication = SchematicPublication(
            visibility=SchematicVisibility(policy.visibility.value),
            license=SchematicLicense(policy.license.value) if policy.license else None,
            rights_attested_at=now if policy.rights_attested else None,
            rights_attested_by_account_id=author_account_id if policy.rights_attested else None,
            published_at=now if policy.rights_attested else None,
        )
        sources = (
            await session.scalars(select(DraftSchematicSource).where(DraftSchematicSource.id.in_(files.schematics)))
        ).all()
        if len(sources) != len(files.schematics):
            raise DraftArtifactsChangedError
        for source in sorted(sources, key=lambda source: source.id == files.primary):
            if source.sha256 is None or source.analysis is None or source.state is not DraftSchematicState.READY:
                raise DraftArtifactsChangedError
            await repository.record_analysis(
                build.id,
                source.sha256,
                decode_analysis(source.analysis),
                primary=source.id == files.primary,
                original_filename=source.filename,
                uploaded_by_account_id=source.uploaded_by_account_id,
                publication=publication,
                launches=launches_from_json(source.launches),
            )
        # Replacing a generated schematic preview may have advanced the revision.
        revision = await session.scalar(select(Build.revision).where(Build.id == build.id))
        assert revision is not None
        build.revision = revision
