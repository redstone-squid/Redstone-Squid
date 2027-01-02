"""The application's unit of work, with a repository for every feature package."""

from typing import TYPE_CHECKING, override

if TYPE_CHECKING:
    # Model repository reads as properties for structural protocol checks.
    cached_property = property
else:
    from functools import cached_property

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm.exc import StaleDataError

from squid.core.accounts.infrastructure.repository import PostgresAccountRepository
from squid.core.actors import ActingContext
from squid.core.attachments.infrastructure import PostgresAttachmentRepository
from squid.core.auth.infrastructure.repository import PostgresApiKeyRepository
from squid.core.auth.infrastructure.sessions import PostgresImpersonationRepository, PostgresWebSessionRepository
from squid.core.auth.infrastructure.viewer import PostgresViewerRepository
from squid.core.builds.infrastructure.compatibility import PostgresVersionReportRepository
from squid.core.builds.infrastructure.embeddings import PostgresBuildIndex
from squid.core.builds.infrastructure.history import BuildHistoryQueries
from squid.core.builds.infrastructure.locks import PostgresBuildLockRepository
from squid.core.builds.infrastructure.moderation import PostgresModeration
from squid.core.builds.infrastructure.queries import PostgresBuildQueries
from squid.core.builds.infrastructure.repository import PostgresBuildRepository
from squid.core.builds.infrastructure.restrictions import PostgresRestrictionRepository
from squid.core.builds.infrastructure.staged_edits import PostgresStagedBuildEditRepository
from squid.core.builds.infrastructure.tags import PostgresBuildTags
from squid.core.cli_auth.repository import PostgresCliAuthorizationRepository
from squid.core.collections.infrastructure.favourites import PostgresFavouriteRepository
from squid.core.collections.infrastructure.repository import PostgresCollectionRepository
from squid.core.collections.infrastructure.saved_filters import PostgresSavedFilterRepository
from squid.core.conversations.infrastructure import PostgresCaseForum, PostgresConversations
from squid.core.creators.infrastructure.repository import PostgresCreatorRepository
from squid.core.diagnostics.infrastructure.repository import PostgresErrorReportRepository
from squid.core.edits.domain import ConcurrentEditError
from squid.core.edits.infrastructure import PostgresEditRepository
from squid.core.errors import InvalidStateError
from squid.core.events.infrastructure.repository import PostgresDomainEventRepository, publish_domain_event
from squid.core.idempotency.infrastructure.crypto import IdempotencyResponseCipher
from squid.core.idempotency.infrastructure.repository import PostgresIdempotencyRepository
from squid.core.media.infrastructure.image_mirrors import PostgresImageMirrorRepository
from squid.core.media.infrastructure.repository import PostgresMediaJobRepository
from squid.core.messages.infrastructure.repository import PostgresMessageRepository
from squid.core.minecraft_auth.infrastructure.repository import PostgresMinecraftAuthorizationRepository
from squid.core.notifications.infrastructure.repository import PostgresNotificationRepository
from squid.core.permissions.infrastructure.repository import (
    PostgresPermissionAdminRepository,
    PostgresPermissionRepository,
)
from squid.core.persistence.provenance import PostgresWorkActivityRepository
from squid.core.persistence.review_history import PostgresReviewArchive
from squid.core.persistence.unit_of_work import SessionUnitOfWork
from squid.core.posts.infrastructure.repository import PostgresPostRepository
from squid.core.records.infrastructure.candidates import PostgresRecordCandidateRepository
from squid.core.records.infrastructure.diagnostics import PostgresRecordDiagnostics
from squid.core.records.infrastructure.doors.multi_size_records import PostgresMultiSizeRecords
from squid.core.records.infrastructure.preview import PostgresPreviewReader
from squid.core.records.infrastructure.publication import PostgresRecordPublication
from squid.core.records.infrastructure.queries import PostgresRecordQueries
from squid.core.records.infrastructure.queue import PostgresRecordQueue
from squid.core.records.infrastructure.settings import PostgresRecordSettings
from squid.core.reports.infrastructure import PostgresCatalogueReportRepository
from squid.core.schematics.infrastructure.jobs import PostgresSchematicJobRepository
from squid.core.schematics.infrastructure.preview_publisher import PostgresSchematicPreviewRepository
from squid.core.schematics.infrastructure.render_jobs import PostgresSchematicRenderJobRepository
from squid.core.schematics.infrastructure.repository import PostgresSchematicRepository
from squid.core.search.infrastructure.embeddings import PostgresSearchEmbeddingQueue
from squid.core.search.infrastructure.fields import PostgresFieldRegistryProvider
from squid.core.search.infrastructure.positions import PostgresCataloguePositionRepository
from squid.core.search.infrastructure.projection import PostgresSearchProjection
from squid.core.search.infrastructure.repository import PostgresSearchBackend
from squid.core.settings.infrastructure.repository import PostgresSettingsRepository
from squid.core.starboard.infrastructure.repository import PostgresStarboardRepository
from squid.core.submissions.infrastructure.attachment_edits import PostgresAttachmentEdits
from squid.core.submissions.infrastructure.finalization_repository import PostgresFinalizationJobRepository
from squid.core.submissions.infrastructure.inference_runs import PostgresInferenceRunRepository
from squid.core.submissions.infrastructure.intake import PostgresAttachmentIntake
from squid.core.submissions.infrastructure.recalculation import PostgresRecalculationProposals
from squid.core.submissions.infrastructure.repository import PostgresDraftRepository
from squid.core.submissions.infrastructure.reviews import PostgresSubmissionReviews
from squid.core.submissions.infrastructure.schematics import PostgresDraftSchematics
from squid.core.suggestions.infrastructure.repository import PostgresSuggestionRepository
from squid.core.sync.infrastructure.repository import PostgresDiscordSyncQueue
from squid.core.tags.infrastructure.repository import PostgresTagDefinitionRepository
from squid.core.unit_of_work import EventFact
from squid.core.versions.infrastructure.repository import PostgresVersionRepository
from squid.core.voting.infrastructure.repository import PostgresVoteRepository


class SqlAlchemyUnitOfWork(SessionUnitOfWork):
    """Expose every feature's repository on one transaction.

    Services declare a protocol naming only the repositories they use; this class satisfies all of
    them. Repositories are built on first use and fail when used outside the active transaction.
    """

    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        context: ActingContext,
        *,
        read_only: bool = False,
        media_base_url: str | None = None,
        verification_code_pepper: str | None = None,
        idempotency_cipher: IdempotencyResponseCipher | None = None,
    ) -> None:
        super().__init__(sessions, context, read_only=read_only)
        self._media_base_url = media_base_url
        self._verification_code_pepper = verification_code_pepper
        self._idempotency_cipher = idempotency_cipher

    async def emit(self, event: EventFact) -> None:
        await publish_domain_event(self._active_session(), event)

    @override
    async def commit(self) -> None:
        try:
            await super().commit()
        except StaleDataError as error:
            # Only `Revisioned` rows have version counters, so a stale write is a lost edit race.
            raise ConcurrentEditError from error

    @override
    async def _before_commit(self) -> None:
        if self._impersonation_use is not None:
            await self.impersonation.count_commit(self._impersonation_use)

    @cached_property
    def review_archive(self) -> PostgresReviewArchive:
        return PostgresReviewArchive(self._active_session)

    @cached_property
    def viewer(self) -> PostgresViewerRepository:
        return PostgresViewerRepository(self._active_session)

    @cached_property
    def impersonation(self) -> PostgresImpersonationRepository:
        return PostgresImpersonationRepository(self._active_session)

    @cached_property
    def edits(self) -> PostgresEditRepository:
        return PostgresEditRepository(self._active_session, self._impersonation_use)

    @cached_property
    def settings(self) -> PostgresSettingsRepository:
        return PostgresSettingsRepository(self._active_session)

    @cached_property
    def messages(self) -> PostgresMessageRepository:
        return PostgresMessageRepository(self._active_session)

    @cached_property
    def posts(self) -> PostgresPostRepository:
        return PostgresPostRepository(self._active_session)

    @cached_property
    def versions(self) -> PostgresVersionRepository:
        return PostgresVersionRepository(self._active_session)

    @cached_property
    def tags(self) -> PostgresTagDefinitionRepository:
        return PostgresTagDefinitionRepository(self._active_session)

    @cached_property
    def error_reports(self) -> PostgresErrorReportRepository:
        return PostgresErrorReportRepository(self._active_session)

    @cached_property
    def starboards(self) -> PostgresStarboardRepository:
        return PostgresStarboardRepository(self._active_session)

    @cached_property
    def permissions(self) -> PostgresPermissionRepository:
        return PostgresPermissionRepository(self._active_session)

    @cached_property
    def permission_admin(self) -> PostgresPermissionAdminRepository:
        return PostgresPermissionAdminRepository(self._active_session)

    @cached_property
    def api_keys(self) -> PostgresApiKeyRepository:
        return PostgresApiKeyRepository(self._active_session)

    @cached_property
    def favourites(self) -> PostgresFavouriteRepository:
        return PostgresFavouriteRepository(self._active_session)

    @cached_property
    def catalogue_positions(self) -> PostgresCataloguePositionRepository:
        return PostgresCataloguePositionRepository(self._active_session)

    @cached_property
    def staged_build_edits(self) -> PostgresStagedBuildEditRepository:
        return PostgresStagedBuildEditRepository(self._active_session)

    @cached_property
    def saved_filters(self) -> PostgresSavedFilterRepository:
        return PostgresSavedFilterRepository(self._active_session)

    @cached_property
    def collections(self) -> PostgresCollectionRepository:
        return PostgresCollectionRepository(self._active_session, self.build_queries)

    @cached_property
    def accounts(self) -> PostgresAccountRepository:
        if self._verification_code_pepper is None:
            message = "Account verification requires a configured pepper."
            raise InvalidStateError(message)
        return PostgresAccountRepository(self._active_session, self._verification_code_pepper)

    @cached_property
    def creators(self) -> PostgresCreatorRepository:
        if self._verification_code_pepper is None:
            message = "Creator handles require a configured pepper."
            raise InvalidStateError(message)
        return PostgresCreatorRepository(self._active_session, self._verification_code_pepper)

    @cached_property
    def cli_authorization(self) -> PostgresCliAuthorizationRepository:
        return PostgresCliAuthorizationRepository(self._active_session)

    @cached_property
    def minecraft_authorization(self) -> PostgresMinecraftAuthorizationRepository:
        return PostgresMinecraftAuthorizationRepository(self._active_session)

    @cached_property
    def web_sessions(self) -> PostgresWebSessionRepository:
        return PostgresWebSessionRepository(self._active_session)

    @cached_property
    def domain_events(self) -> PostgresDomainEventRepository:
        return PostgresDomainEventRepository(self._active_session)

    @cached_property
    def reconciliation(self) -> PostgresDiscordSyncQueue:
        return PostgresDiscordSyncQueue(self._active_session)

    @cached_property
    def notifications(self) -> PostgresNotificationRepository:
        return PostgresNotificationRepository(self._active_session)

    @cached_property
    def votes(self) -> PostgresVoteRepository:
        return PostgresVoteRepository(self._active_session)

    @cached_property
    def record_settings(self) -> PostgresRecordSettings:
        return PostgresRecordSettings(self._active_session, self.record_queue)

    @cached_property
    def record_queue(self) -> PostgresRecordQueue:
        return PostgresRecordQueue(self._active_session)

    @cached_property
    def record_publication(self) -> PostgresRecordPublication:
        return PostgresRecordPublication(self._active_session, self.record_queue, self.multi_size_records)

    @cached_property
    def record_queries(self) -> PostgresRecordQueries:
        return PostgresRecordQueries(self._active_session)

    @cached_property
    def record_diagnostics(self) -> PostgresRecordDiagnostics:
        return PostgresRecordDiagnostics(self._active_session)

    @cached_property
    def multi_size_records(self) -> PostgresMultiSizeRecords:
        return PostgresMultiSizeRecords(self._active_session)

    @cached_property
    def record_previews(self) -> PostgresPreviewReader:
        return PostgresPreviewReader(self._active_session, self.record_settings, self.record_publication)

    @cached_property
    def record_candidates(self) -> PostgresRecordCandidateRepository:
        return PostgresRecordCandidateRepository(self._active_session)

    @cached_property
    def idempotency(self) -> PostgresIdempotencyRepository:
        return PostgresIdempotencyRepository(self._active_session, self._idempotency_cipher)

    @cached_property
    def build_history(self) -> BuildHistoryQueries:
        return BuildHistoryQueries(self._active_session)

    @cached_property
    def build_queries(self) -> PostgresBuildQueries:
        return PostgresBuildQueries(self._active_session, media_base_url=self._media_base_url)

    @cached_property
    def submission_reviews(self) -> PostgresSubmissionReviews:
        return PostgresSubmissionReviews(self._active_session)

    @cached_property
    def conversations(self) -> PostgresConversations:
        return PostgresConversations(self._active_session)

    @cached_property
    def case_forum(self) -> PostgresCaseForum:
        return PostgresCaseForum(self._active_session)

    @cached_property
    def builds(self) -> PostgresBuildRepository:
        return PostgresBuildRepository(self._active_session, media_base_url=self._media_base_url)

    @cached_property
    def moderation(self) -> PostgresModeration:
        return PostgresModeration(self._active_session, self.builds)

    @cached_property
    def version_reports(self) -> PostgresVersionReportRepository:
        return PostgresVersionReportRepository(self._active_session)

    @cached_property
    def build_locks(self) -> PostgresBuildLockRepository:
        return PostgresBuildLockRepository(self._active_session)

    @cached_property
    def submission_drafts(self) -> PostgresDraftRepository:
        return PostgresDraftRepository(self._active_session)

    @cached_property
    def finalization_jobs(self) -> PostgresFinalizationJobRepository:
        return PostgresFinalizationJobRepository(self._active_session)

    @cached_property
    def recalculation_proposals(self) -> PostgresRecalculationProposals:
        return PostgresRecalculationProposals(self._active_session)

    @cached_property
    def attachment_edits(self) -> PostgresAttachmentEdits:
        return PostgresAttachmentEdits(self._active_session)

    @cached_property
    def attachment_intake(self) -> PostgresAttachmentIntake:
        return PostgresAttachmentIntake(self._active_session)

    @cached_property
    def draft_schematics(self) -> PostgresDraftSchematics:
        return PostgresDraftSchematics(self._active_session)

    @cached_property
    def inference_runs(self) -> PostgresInferenceRunRepository:
        return PostgresInferenceRunRepository(self._active_session)

    @cached_property
    def catalogue_reports(self) -> PostgresCatalogueReportRepository:
        return PostgresCatalogueReportRepository(self._active_session)

    @cached_property
    def image_mirrors(self) -> PostgresImageMirrorRepository:
        return PostgresImageMirrorRepository(self._active_session)

    @cached_property
    def attachments(self) -> PostgresAttachmentRepository:
        return PostgresAttachmentRepository(self._active_session)

    @cached_property
    def media_jobs(self) -> PostgresMediaJobRepository:
        return PostgresMediaJobRepository(self._active_session)

    @cached_property
    def restrictions(self) -> PostgresRestrictionRepository:
        return PostgresRestrictionRepository(self._active_session)

    @cached_property
    def build_tags(self) -> PostgresBuildTags:
        return PostgresBuildTags(self._active_session)

    @cached_property
    def build_vectors(self) -> PostgresBuildIndex:
        return PostgresBuildIndex(self._active_session)

    @cached_property
    def search(self) -> PostgresSearchBackend:
        return PostgresSearchBackend(self._active_session)

    @cached_property
    def search_fields(self) -> PostgresFieldRegistryProvider:
        return PostgresFieldRegistryProvider(self._active_session)

    @cached_property
    def search_embeddings(self) -> PostgresSearchEmbeddingQueue:
        return PostgresSearchEmbeddingQueue(self._active_session)

    @cached_property
    def search_projection(self) -> PostgresSearchProjection:
        return PostgresSearchProjection(self._active_session)

    @cached_property
    def work_activity(self) -> PostgresWorkActivityRepository:
        return PostgresWorkActivityRepository(self._active_session)

    @cached_property
    def suggestions(self) -> PostgresSuggestionRepository:
        return PostgresSuggestionRepository(self._active_session)

    @cached_property
    def schematic_jobs(self) -> PostgresSchematicJobRepository:
        return PostgresSchematicJobRepository(self._active_session)

    @cached_property
    def schematic_renders(self) -> PostgresSchematicRenderJobRepository:
        return PostgresSchematicRenderJobRepository(self._active_session)

    @cached_property
    def schematic_previews(self) -> PostgresSchematicPreviewRepository:
        return PostgresSchematicPreviewRepository(self._active_session)

    @cached_property
    def schematic_metadata(self) -> PostgresSchematicRepository:
        return PostgresSchematicRepository(self._active_session)
