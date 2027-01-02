"""Construct each process's services and register their cleanup callbacks.

The API, bot, and worker use different service bundles, but many services need
the same database, permission cache, or external client. Infrastructure creates
each dependency on first use and shares it within one bundle. The create_*_runtime
functions return an ApplicationRuntime that owns the resulting resources.

The runtime owns its database even when the caller supplies it. It closes adapters
before the database so their shutdown work can still use a database connection.
"""

import logging
import math
from collections.abc import Callable, Hashable, Sequence
from contextlib import AsyncExitStack
from functools import cached_property, partial
from importlib import resources

import anyio
import httpx
from whenever import Instant

from squid.bootstrap.records import RecordServices
from squid.bootstrap.schematics import SchematicResources, create_schematic_service
from squid.bootstrap.submissions import SubmissionServices
from squid.bootstrap.suggestions import API_SOURCES, BOT_SOURCES, FORM_SOURCES, SourceGroups, build_registry
from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.config import BotIdentityConfig, RuntimeConfig, load_build_config
from squid.core.accounts.application import AccountService
from squid.core.accounts.application.edits import (
    PROFILE_CLEAR,
    PROFILE_EDIT,
    UNLINK_EDIT,
    VISIBILITY_EDIT,
    AccountProfileClear,
    AccountProfileEdit,
    AccountUnlinkEdit,
    AccountVisibilityEdit,
)
from squid.core.accounts.application.services import generate_verification_code
from squid.core.accounts.application.usernames import fill_discord_usernames
from squid.core.accounts.infrastructure.export import AccountExports
from squid.core.accounts.infrastructure.mojang import MojangClient
from squid.core.actors import ActingContext
from squid.core.answer_cache import AnswerSharing
from squid.core.artifacts import ArtifactStore
from squid.core.artifacts.infrastructure import create_artifact_store
from squid.core.attachments.service import AttachmentService
from squid.core.auth.application import ApiKeyService
from squid.core.auth.application.providers import PROVIDER_FACTORIES, OAuthProvider
from squid.core.auth.application.viewer import ViewerQueries
from squid.core.auth.application.web import WebSessionService, purge_web_sessions
from squid.core.auth.impersonation import ImpersonationService
from squid.core.auth.infrastructure.turnstile import Turnstile
from squid.core.builds.application import (
    BuildCompatibilityService,
    BuildEmbeddingService,
    BuildInferenceService,
    BuildQueryService,
    BuildService,
    RestrictionService,
)
from squid.core.builds.application.category_edits import BUILD_CATEGORY_EDIT, BuildCategoryEdit
from squid.core.builds.application.edits import BUILD_EDIT, BUILD_STATUS_EDIT, BuildFieldsEdit, BuildStatusEdit
from squid.core.builds.application.locks import BuildLockService, BuildLockTracker
from squid.core.builds.application.moderation import BuildModeration
from squid.core.builds.application.queries import BuildChoiceCache
from squid.core.builds.application.restrictions import RestrictionDefinition
from squid.core.builds.application.staged_edits import StagedBuildEdits
from squid.core.builds.application.tag_review import TagReview
from squid.core.builds.application.tag_service import BuildTagService
from squid.core.builds.infrastructure.embeddings import OpenAIEmbeddingModel
from squid.core.builds.infrastructure.schematic_summary import SchematicServiceSummaryProvider
from squid.core.builds.infrastructure.text_generation import OpenAITextGenerator
from squid.core.cache import TtlCache
from squid.core.catalogue.application import CatalogueStatsService
from squid.core.catalogue.domain.baseline import BaselinePreferences
from squid.core.catalogue_exports import CatalogueExports
from squid.core.cli_auth import CliAuthorizationService, CliSecretCodec
from squid.core.collections.favourites import FavouriteService
from squid.core.collections.saved_filters import SavedFilterService
from squid.core.collections.service import CollectionService
from squid.core.conversations.application import CaseForum, Conversations
from squid.core.creators.application.services import CreatorService
from squid.core.creators.infrastructure.youtube import YouTubeChannels
from squid.core.diagnostics.application import ErrorReportService
from squid.core.edits.application import EditExecutor
from squid.core.events.application import DomainEventService
from squid.core.events.infrastructure.listener import DomainEventWakeListener
from squid.core.idempotency import IdempotencyService
from squid.core.idempotency.infrastructure import IdempotencyResponseCipher
from squid.core.media.application.build_media import PublishedBuildMedia
from squid.core.media.application.image_mirrors import BuildMediaWorker
from squid.core.media.application.jobs import MediaProcessingJobRunner, MediaProcessingJobService, MediaStorageCleanup
from squid.core.media.application.services import MediaProcessingService
from squid.core.media.domain import MediaLimits
from squid.core.media.infrastructure import FfmpegMediaProcessor, MediaProcessLimits
from squid.core.media.infrastructure.bilibili import look_up_bilibili_video
from squid.core.media.infrastructure.image_mirrors import BuildImageSourceFetcher
from squid.core.messages.application import MessageService
from squid.core.minecraft_auth.application import InstallationCredentialService, PlayerAuthorizationService
from squid.core.minecraft_auth.application.crypto import MinecraftSecretCodec
from squid.core.notifications import NotificationService
from squid.core.notifications.edits import (
    INBOX_EDIT,
    PREFERENCES_EDIT,
    SUBSCRIPTIONS_EDIT,
    InboxReadEdit,
    NotificationPreferencesEdit,
    NotificationSubscriptionsEdit,
)
from squid.core.permissions.application import (
    PermissionAdministrationService,
    PermissionEpochWatcher,
    PermissionService,
    SubjectRuleCache,
)
from squid.core.permissions.application.edits import (
    ASSIGNMENT_EDIT,
    BULK_ASSIGNMENT_EDIT,
    GRANT_EDIT,
    INCLUDE_EDIT,
    PATTERN_EDIT,
    RANK_EDIT,
    ROLE_CREATE,
    ROLE_DELETE,
    PermissionAssignmentBatchEdit,
    PermissionAssignmentEdit,
    PermissionGrantEdit,
    PermissionIncludeEdit,
    PermissionPatternEdit,
    PermissionRankEdit,
    PermissionRoleCreation,
    PermissionRoleDeletion,
)
from squid.core.permissions.infrastructure.discord_members import AccountDiscordIds, DiscordRestGuildMembers
from squid.core.permissions.infrastructure.repository import (
    EPOCH_CHANNEL,
)
from squid.core.persistence.engine import DatabaseEngine
from squid.core.persistence.topic_bridge import open_topic_bridge
from squid.core.persistence.unit_of_work import ExportSnapshots, UnitOfWorkBuilder, export_snapshot
from squid.core.persistence.wake_listener import WORKER_JOBS_CHANNEL, PostgresWakeListener
from squid.core.posts.application import PostService
from squid.core.records.application import PublicRecordQueryService
from squid.core.records.application.doors.any_opening import OpeningComparison, OpeningRecordService, OpeningSizes
from squid.core.records.application.doors.queries import DoorRecordQueryService
from squid.core.records.application.doors.spans import SpanAnalyses
from squid.core.records.application.preview import CandidateCache
from squid.core.records.application.queries import RecordListingCache
from squid.core.reports.application import CatalogueReports
from squid.core.review_queues import ReviewHistory
from squid.core.schematics.application import SchematicJobService, SchematicRenderJobService, SchematicService
from squid.core.search.application import SearchEmbeddingService, SearchService
from squid.core.search.application.positions import CataloguePositions
from squid.core.search.application.projection import refresh_search_index
from squid.core.settings.application import SettingsService
from squid.core.settings.application.discord import RuntimeDiscordReferences
from squid.core.settings.application.edits import GUILD_EDIT, RUNTIME_EDIT, GuildSettingsEdit, RuntimeSettingsEdit
from squid.core.settings.domain.runtime import RuntimeSettings
from squid.core.settings.infrastructure.discord_rest import DiscordRestDirectory
from squid.core.starboard.application import StarboardService
from squid.core.starboard.application.edits import (
    STARBOARD_CREATE,
    STARBOARD_DELETE,
    STARBOARD_EDIT,
    StarboardCreation,
    StarboardDeletion,
    StarboardEdit,
)
from squid.core.submissions.application.attachment_edits import DRAFT_ATTACHMENTS, DraftAttachmentsEdit
from squid.core.submissions.application.decisions import SubmissionReviews
from squid.core.submissions.application.edits import DRAFT_ANSWERS, DraftAnswersEdit
from squid.core.suggestions.application import SuggestionService
from squid.core.suggestions.application.queries import SuggestionQueryService
from squid.core.suggestions.infrastructure.cache import SuggestionCache
from squid.core.sync import DiscordReconciliationService
from squid.core.tags.application import TagService
from squid.core.tags.application.edits import (
    ALIAS_EDIT,
    MODERATION_EDIT,
    PROPOSAL_EDIT,
    TagAliasEdit,
    TagModerationEdit,
    TagProposalEdit,
)
from squid.core.unit_of_work import UnitOfWorkFactory
from squid.core.versions.application.services import VersionService
from squid.core.voting.application import VoteService
from squid.core.voting.application.recount import BallotRecounter
from squid.core.voting.infrastructure.discord_cards import DiscordVoteCards
from squid.core.work_activity import purge_work_activity
from squid.discord_rest import RestOnlyClient, rest_client
from squid.runtime import ApiApplication, ApplicationRuntime, BotApplication, WorkerApplication, WorkerRuntime
from squid.worker.queue_health import PostgresQueueHealthMonitor

logger = logging.getLogger(__name__)


class Infrastructure:
    """Build process-wide adapters and shared state once, and register their cleanup.

    Cached properties let dependents share adapters without constructing unused ones.
    Nothing here knows who is calling; `open` builds the services for one invocation.
    The caller must close the supplied AsyncExitStack on shutdown.
    """

    def __init__(
        self,
        db: DatabaseEngine,
        config: RuntimeConfig,
        resources_stack: AsyncExitStack,
        *,
        suggestion_sources: SourceGroups = FORM_SOURCES,
    ) -> None:
        self.suggestion_sources = suggestion_sources
        self.db = db
        self.config = config
        self.resources = resources_stack

    def open(self, context: ActingContext) -> Services:
        """Return the services acting for `context`."""
        return Services(self, context)

    def unit_of_work(self, *, read_only: bool = False) -> UnitOfWorkBuilder[SqlAlchemyUnitOfWork]:
        """Build the configured unit of work on given sessions, such as an export snapshot's."""
        return partial(
            SqlAlchemyUnitOfWork,
            read_only=read_only,
            verification_code_pepper=self.config.verification_code_pepper.get_secret_value(),
            idempotency_cipher=self.idempotency_cipher,
            media_base_url=str(base)
            if (base := self.config.media.public_base_url or self.config.schematics.render_public_base_url)
            else None,
        )

    @cached_property
    def background_uow_factory(self) -> UnitOfWorkFactory[SqlAlchemyUnitOfWork]:
        """Units of work for process-wide adapters that read shared state on nobody's behalf."""
        return partial(self.unit_of_work(), self.db.async_session, ActingContext.worker("infrastructure"))

    @cached_property
    def idempotency_cipher(self) -> IdempotencyResponseCipher | None:
        encryption = self.config.idempotency_encryption
        if encryption is None:
            return None
        return IdempotencyResponseCipher(active_key_id=encryption.active_key_id, keys=encryption.decoded_keys())

    @cached_property
    def title_baselines(self) -> TtlCache[None, BaselinePreferences]:
        return TtlCache(ttl_seconds=30)

    @cached_property
    def restriction_definitions(self) -> TtlCache[None, Sequence[RestrictionDefinition]]:
        return TtlCache(ttl_seconds=math.inf)

    @cached_property
    def suggestion_cache(self) -> SuggestionCache:
        return TtlCache()

    @cached_property
    def server_releases(self) -> TtlCache[str, str | None]:
        return TtlCache(ttl_seconds=300.0)

    @cached_property
    def preview_candidates(self) -> CandidateCache:
        return CandidateCache()

    @cached_property
    def build_lock_tracker(self) -> BuildLockTracker:
        return BuildLockTracker()

    @cached_property
    def answer_sharing(self) -> AnswerSharing:
        return AnswerSharing()

    @cached_property
    def record_listings(self) -> RecordListingCache:
        return RecordListingCache(self.answer_sharing)

    @cached_property
    def opening_comparisons(self) -> TtlCache[Hashable, OpeningComparison]:
        return TtlCache(max_entries=256)

    @cached_property
    def opening_sizes(self) -> TtlCache[Hashable, OpeningSizes]:
        return TtlCache(max_entries=256)

    @cached_property
    def build_choices(self) -> BuildChoiceCache:
        return BuildChoiceCache(self.answer_sharing)

    @cached_property
    def record_compute_limiter(self) -> anyio.CapacityLimiter:
        return anyio.CapacityLimiter(1)

    @cached_property
    def span_analyses(self) -> SpanAnalyses:
        return SpanAnalyses()

    @cached_property
    def door_point_lookups(self) -> anyio.CapacityLimiter:
        return anyio.CapacityLimiter(2)

    @cached_property
    def permission_cache(self) -> SubjectRuleCache:
        return SubjectRuleCache()

    @cached_property
    def permission_epoch(self) -> PermissionEpochWatcher:
        """Watch permission changes using the same cache as this process's checks.

        Polling notices grants written by other processes. The optional PostgreSQL
        listener wakes the watcher sooner.
        """
        listener = (
            None
            if self.config.database.listener_url is None
            else PostgresWakeListener(self.config.database.listener_url, channel=EPOCH_CHANNEL)
        )
        return PermissionEpochWatcher(self.permission_cache, uow_factory=self.background_uow_factory, listener=listener)

    @cached_property
    def embedding_model(self) -> OpenAIEmbeddingModel:
        model = OpenAIEmbeddingModel.from_config(self.config.embeddings)
        self.resources.push_async_callback(model.aclose)
        return model

    @cached_property
    def text_generator(self) -> OpenAITextGenerator:
        generator = OpenAITextGenerator.from_config(self.config.openai)
        self.resources.push_async_callback(generator.aclose)
        return generator

    @cached_property
    def inference_prompt(self) -> str:
        return resources.files("squid.core.builds.infrastructure").joinpath("prompt.txt").read_text(encoding="utf-8")

    @cached_property
    def human_check(self) -> Turnstile | None:
        if self.config.turnstile_secret is None:
            return None
        http = httpx.AsyncClient(timeout=10)
        self.resources.push_async_callback(http.aclose)
        return Turnstile(self.config.turnstile_secret.get_secret_value(), http)

    @cached_property
    def youtube_channels(self) -> YouTubeChannels | None:
        key = self.config.youtube.api_key
        if key is None:
            return None
        http = httpx.AsyncClient(timeout=10)
        self.resources.push_async_callback(http.aclose)
        return YouTubeChannels(key.get_secret_value(), http)

    @cached_property
    def discord_directory(self) -> DiscordRestDirectory | None:
        client = self.discord_rest_client
        return None if client is None else DiscordRestDirectory(client)

    @cached_property
    def runtime_discord_references(self) -> RuntimeDiscordReferences:
        return RuntimeDiscordReferences(
            self.discord_directory,
            owner_guild_id=BotIdentityConfig().owner_server_id,
        )

    @cached_property
    def artifacts(self) -> ArtifactStore:
        store = create_artifact_store(self.config.object_storage)
        self.resources.push_async_callback(store.aclose)
        return store

    @cached_property
    def media_processor(self) -> FfmpegMediaProcessor:
        media = self.config.media
        processor = FfmpegMediaProcessor(
            ffmpeg=media.ffmpeg,
            ffprobe=media.ffprobe,
            process_limits=MediaProcessLimits(
                probe_timeout_seconds=media.probe_timeout_seconds,
                poster_timeout_seconds=media.poster_timeout_seconds,
                memory_bytes=media.memory_bytes,
                cpu_seconds=media.cpu_seconds,
                max_open_files=media.max_open_files,
                threads=media.threads,
            ),
        )
        self.resources.push_async_callback(processor.aclose)
        return processor

    @cached_property
    def schematic_resources(self) -> SchematicResources:
        resources = SchematicResources.create(self.config.schematics, render_capable=True)
        self.resources.push_async_callback(resources.aclose)
        return resources

    @cached_property
    def discord_rest_client(self) -> RestOnlyClient | None:
        """The gateway-less bot-token client shared by every adapter, so they share rate-limit accounting."""
        if self.config.discord_bot_token is None:
            return None
        client = rest_client(
            self.config.discord_bot_token.get_secret_value(),
            api_url=str(self.config.upstream_http.discord_api_url),
        )
        self.resources.push_async_callback(client.close)
        return client

    @cached_property
    def discord_guild_members(self) -> DiscordRestGuildMembers | None:
        """Live guild roles over REST, for build votes, permission explanations and worker recounts."""
        client = self.discord_rest_client
        if client is None:
            return None
        return DiscordRestGuildMembers(client, discord_ids=AccountDiscordIds(self.background_uow_factory))

    @cached_property
    def mojang(self) -> MojangClient:
        client = MojangClient(profile_url=str(self.config.upstream_http.mojang_profile_url))
        self.resources.push_async_callback(client.aclose)
        return client

    @cached_property
    def oauth_providers(self) -> dict[str, OAuthProvider]:
        """Every browser login provider this deployment has credentials for.

        The httpx client is owned here rather than by a provider, so adding a second
        provider shares one connection pool instead of opening a second.
        """
        clients = {} if self.config.oauth is None else self.config.oauth.clients()
        if not clients:
            return {}
        http = httpx.AsyncClient(timeout=10)
        self.resources.push_async_callback(http.aclose)
        providers: dict[str, OAuthProvider] = {}
        for provider, credentials in clients.items():
            factory = PROVIDER_FACTORIES.get(provider)
            if factory is None:
                continue
            adapter = factory(credentials, http, upstreams=self.config.upstream_http)
            providers[adapter.slug] = adapter
        return providers


class Services:
    """Build the services of one invocation on first use.

    Every service here acts for `context`: its units of work record the invocation,
    and services that authorize act as its effective actor.
    """

    def __init__(self, infra: Infrastructure, context: ActingContext) -> None:
        self.infra = infra
        self.context = context
        self.config = infra.config

    @cached_property
    def uow_factory(self) -> UnitOfWorkFactory[SqlAlchemyUnitOfWork]:
        return partial(self.infra.unit_of_work(), self.infra.db.async_session, self.context)

    @cached_property
    def read_uow_factory(self) -> UnitOfWorkFactory[SqlAlchemyUnitOfWork]:
        return partial(self.infra.unit_of_work(read_only=True), self.infra.db.async_session, self.context)

    @cached_property
    def snapshots(self) -> ExportSnapshots[SqlAlchemyUnitOfWork]:
        return partial(export_snapshot, self.infra.db.async_session, self.infra.unit_of_work(), self.context)

    @cached_property
    def restrictions(self) -> RestrictionService:
        return RestrictionService(uow_factory=self.uow_factory, definitions=self.infra.restriction_definitions)

    @cached_property
    def build_tags(self) -> BuildTagService:
        return BuildTagService(uow_factory=self.uow_factory)

    @cached_property
    def permissions(self) -> PermissionService:
        return PermissionService(uow_factory=self.uow_factory, cache=self.infra.permission_cache)

    @cached_property
    def permission_admin(self) -> PermissionAdministrationService:
        return PermissionAdministrationService(
            self.permissions,
            uow_factory=self.uow_factory,
            members=self.infra.discord_guild_members,
            actor=self.context.effective,
        )

    @cached_property
    def versions(self) -> VersionService:
        return VersionService(uow_factory=self.uow_factory, actor=self.context.effective)

    @cached_property
    def build_embeddings(self) -> BuildEmbeddingService:
        return BuildEmbeddingService(self.infra.embedding_model, uow_factory=self.uow_factory)

    @cached_property
    def build_locks(self) -> BuildLockService:
        return BuildLockService(uow_factory=self.uow_factory, tracker=self.infra.build_lock_tracker)

    @cached_property
    def builds(self) -> BuildService:
        return BuildService(
            self.build_locks,
            self.restrictions,
            self.build_tags,
            permissions=self.permissions,
            uow_factory=self.uow_factory,
            actor=self.context.effective,
        )

    @cached_property
    def build_compatibility(self) -> BuildCompatibilityService:
        return BuildCompatibilityService(
            uow_factory=self.uow_factory, permissions=self.permissions, actor=self.context.effective
        )

    @cached_property
    def build_queries(self) -> BuildQueryService:
        return BuildQueryService(
            self.build_embeddings,
            self.permissions,
            uow_factory=self.read_uow_factory,
            actor=self.context.effective,
            choices=self.infra.build_choices,
        )

    @cached_property
    def catalogue_reports(self) -> CatalogueReports:
        return CatalogueReports(
            self.uow_factory,
            self.permissions,
            self.build_queries,
            self.public_records,
            self.edits,
            self.infra.human_check,
            actor=self.context.effective,
        )

    @cached_property
    def build_inference(self) -> BuildInferenceService:
        return BuildInferenceService(
            self.infra.text_generator, self.build_tags, self.versions, self.infra.inference_prompt
        )

    @cached_property
    def tag_review(self) -> TagReview:
        return TagReview(self.uow_factory, self.tags, self.edits, self.permissions, actor=self.context.effective)

    @cached_property
    def settings(self) -> SettingsService:
        return SettingsService(
            uow_factory=self.uow_factory,
            permissions=self.permissions,
            discord=self.infra.runtime_discord_references,
            baselines=self.infra.title_baselines,
            actor=self.context.effective,
        )

    @cached_property
    def edits(self) -> EditExecutor[SqlAlchemyUnitOfWork]:
        return EditExecutor(
            self.uow_factory,
            {
                DRAFT_ATTACHMENTS: DraftAttachmentsEdit(self.submissions.drafts, self.media_jobs.limits),
                DRAFT_ANSWERS: DraftAnswersEdit(self.submissions.drafts),
                ALIAS_EDIT: TagAliasEdit(self.permissions),
                PROPOSAL_EDIT: TagProposalEdit(),
                MODERATION_EDIT: TagModerationEdit(self.permissions),
                GRANT_EDIT: PermissionGrantEdit(self.permission_admin),
                BULK_ASSIGNMENT_EDIT: PermissionAssignmentBatchEdit(self.permission_admin),
                ASSIGNMENT_EDIT: PermissionAssignmentEdit(self.permission_admin),
                RANK_EDIT: PermissionRankEdit(self.permission_admin),
                PATTERN_EDIT: PermissionPatternEdit(self.permission_admin),
                INCLUDE_EDIT: PermissionIncludeEdit(self.permission_admin),
                ROLE_CREATE: PermissionRoleCreation(self.permission_admin),
                ROLE_DELETE: PermissionRoleDeletion(self.permission_admin),
                BUILD_EDIT: BuildFieldsEdit(self.builds),
                BUILD_STATUS_EDIT: BuildStatusEdit(self.permissions),
                BUILD_CATEGORY_EDIT: BuildCategoryEdit(self.builds, self.permissions),
                RUNTIME_EDIT: RuntimeSettingsEdit(
                    self.permissions, RuntimeSettings(), self.infra.runtime_discord_references
                ),
                GUILD_EDIT: GuildSettingsEdit(self.permissions),
                PROFILE_CLEAR: AccountProfileClear(self.permissions),
                PROFILE_EDIT: AccountProfileEdit(self.permissions),
                VISIBILITY_EDIT: AccountVisibilityEdit(self.permissions),
                UNLINK_EDIT: AccountUnlinkEdit(self.permissions),
                STARBOARD_EDIT: StarboardEdit(self.permissions),
                STARBOARD_CREATE: StarboardCreation(self.permissions),
                STARBOARD_DELETE: StarboardDeletion(self.permissions),
                PREFERENCES_EDIT: NotificationPreferencesEdit(self.permissions),
                SUBSCRIPTIONS_EDIT: NotificationSubscriptionsEdit(self.permissions),
                INBOX_EDIT: InboxReadEdit(self.permissions),
            },
        )

    @cached_property
    def notifications(self) -> NotificationService:
        return NotificationService(
            permissions=self.permissions,
            uow_factory=self.uow_factory,
            runtime_settings=self.settings.get_runtime,
            actor=self.context.effective,
        )

    @cached_property
    def records(self) -> RecordServices:
        return RecordServices(self)

    @cached_property
    def public_records(self) -> PublicRecordQueryService:
        return PublicRecordQueryService(
            self.build_queries, uow_factory=self.uow_factory, listings=self.infra.record_listings
        )

    @cached_property
    def door_record_queries(self) -> DoorRecordQueryService:
        return DoorRecordQueryService(uow_factory=self.read_uow_factory, lookups=self.infra.door_point_lookups)

    @cached_property
    def opening_records(self) -> OpeningRecordService:
        return OpeningRecordService(
            self.build_queries,
            uow_factory=self.read_uow_factory,
            lookups=self.infra.door_point_lookups,
            comparisons=self.infra.opening_comparisons,
            sizes=self.infra.opening_sizes,
        )

    @cached_property
    def published_build_media(self) -> PublishedBuildMedia | None:
        base_url = self.config.media.public_base_url or self.config.schematics.render_public_base_url
        if base_url is None:
            return None
        return PublishedBuildMedia(self.uow_factory, self.infra.artifacts, public_base_url=str(base_url))

    @cached_property
    def attachments(self) -> AttachmentService:
        return AttachmentService(self.uow_factory, self.infra.artifacts)

    @cached_property
    def media_jobs(self) -> MediaProcessingJobService:
        """Build durable media metadata services even when processing is disabled."""
        return MediaProcessingJobService(
            self.infra.artifacts,
            uow_factory=self.uow_factory,
            limits=MediaLimits(),
            max_attempts=self.config.media.job_max_attempts,
            actor=self.context.effective,
        )

    @cached_property
    def enabled_media_jobs(self) -> MediaProcessingJobService | None:
        if not self.config.media.enabled:
            return None
        return self.media_jobs

    @cached_property
    def media_cleanup(self) -> MediaStorageCleanup:
        return MediaStorageCleanup(self.media_jobs, self.infra.artifacts, actor=self.context.effective)

    @cached_property
    def media_processing(self) -> MediaProcessingService:
        return MediaProcessingService(self.infra.media_processor, limits=self.media_jobs.limits)

    @cached_property
    def schematic_jobs(self) -> SchematicJobService:
        return SchematicJobService(
            uow_factory=self.uow_factory,
            max_attempts=self.config.schematics.job_max_attempts,
            retention_hours=self.config.schematics.job_retention_hours,
            actor=self.context.effective,
        )

    @cached_property
    def schematics(self) -> SchematicService:
        return create_schematic_service(
            self.config.schematics,
            self.infra.artifacts,
            self.schematic_jobs,
            self.infra.schematic_resources,
            versions=self.versions,
            permissions=self.permissions,
            uow_factory=self.uow_factory,
            actor=self.context.effective,
        )

    @cached_property
    def tags(self) -> TagService:
        return TagService(uow_factory=self.uow_factory)

    @cached_property
    def submissions(self) -> SubmissionServices:
        return SubmissionServices(
            uow_factory=self.uow_factory,
            context=self.context,
            permissions=self.permissions,
            builds=self.builds,
            build_inference=self.build_inference,
            artifacts=self.infra.artifacts,
            schematics=self.schematics,
            media_metadata=self.media_jobs,
            media_jobs=self.enabled_media_jobs,
            suggestions=self.suggestions,
            tags=self.tags,
            versions=self.versions,
            minecraft_installations=(
                self.minecraft_installations if self.config.minecraft_auth.sponsor_attribution_enabled else None
            ),
            server_releases=self.infra.server_releases,
            attempts=lambda attempt: self.infra.open(attempt).submissions,
            inferred_capacity=self.config.submissions.inferred_draft_capacity,
            compatibility_servers=self.config.submissions.compatibility_servers,
            max_schematic_bytes=self.config.schematics.max_upload_bytes,
        )

    @cached_property
    def search(self) -> SearchService:
        return SearchService(
            uow_factory=self.uow_factory, builds=self.build_queries, embedding_model=self.infra.embedding_model
        )

    @cached_property
    def suggestion_queries(self) -> SuggestionQueryService:
        return SuggestionQueryService(uow_factory=self.read_uow_factory)

    @cached_property
    def suggestions(self) -> SuggestionService:
        return SuggestionService(
            build_registry(self, self.infra.suggestion_sources),
            actor=self.context.effective,
        )

    @cached_property
    def starboards(self) -> StarboardService:
        return StarboardService(uow_factory=self.uow_factory, actor=self.context.effective)

    @cached_property
    def search_embeddings(self) -> SearchEmbeddingService:
        return SearchEmbeddingService(
            self.infra.embedding_model,
            uow_factory=self.uow_factory,
            attempts=lambda attempt: self.infra.open(attempt).search_embeddings,
        )

    @cached_property
    def votes(self) -> VoteService:
        # Build reviews are shared across every guild with a vote channel, so their
        # weights answer to the network's own server. BotIdentityConfig is
        # code-owned, so reading it here matches what the bot itself uses.
        return VoteService(
            uow_factory=self.uow_factory,
            build_owner_guild_id=BotIdentityConfig().owner_server_id,
            members=self.infra.discord_guild_members,
            actor=self.context.effective,
        )

    @cached_property
    def rest_ballot_recounter(self) -> BallotRecounter | None:
        """Recount ballots through Discord's REST API, for processes without a gateway."""
        client = self.infra.discord_rest_client
        members = self.infra.discord_guild_members
        if client is None or members is None:
            return None
        return BallotRecounter(self.votes, DiscordVoteCards(client), self.accounts, members)

    @cached_property
    def accounts(self) -> AccountService:
        return AccountService(
            self.infra.mojang.get_username,
            generate_verification_code,
            uow_factory=self.uow_factory,
            actor=self.context.effective,
        )

    @cached_property
    def creators(self) -> CreatorService:
        return CreatorService(
            uow_factory=self.uow_factory, actor=self.context.effective, channels=self.infra.youtube_channels
        )

    @cached_property
    def minecraft_installations(self) -> InstallationCredentialService | None:
        pepper = self.config.minecraft_auth.pepper
        if pepper is None:
            return None
        return InstallationCredentialService(
            MinecraftSecretCodec(pepper.get_secret_value().encode()),
            uow_factory=self.uow_factory,
            actor=self.context.effective,
        )

    @cached_property
    def minecraft_player_authorization(self) -> PlayerAuthorizationService | None:
        pepper = self.config.minecraft_auth.pepper
        if pepper is None:
            return None
        return PlayerAuthorizationService(
            MinecraftSecretCodec(pepper.get_secret_value().encode()),
            uow_factory=self.uow_factory,
            actor=self.context.effective,
        )

    @cached_property
    def web_auth(self) -> WebSessionService | None:
        """Browser login over every provider this deployment has credentials for."""
        oauth = self.config.oauth
        if oauth is None or self.config.session_pepper is None or not self.infra.oauth_providers:
            return None
        return WebSessionService(
            self.infra.oauth_providers,
            oauth.session_ttl_hours,
            self.config.session_pepper.get_secret_value(),
            uow_factory=self.uow_factory,
        )

    @cached_property
    def cli_authorization(self) -> CliAuthorizationService | None:
        pepper = self.config.cli_auth.pepper
        if pepper is None:
            return None
        return CliAuthorizationService(
            CliSecretCodec(pepper.get_secret_value().encode()),
            uow_factory=self.uow_factory,
            actor=self.context.effective,
        )

    @cached_property
    def error_reports(self) -> ErrorReportService:
        return ErrorReportService(
            permissions=self.permissions,
            uow_factory=self.uow_factory,
            retention_hours=self.config.diagnostics.retention_hours,
            max_traceback_chars=self.config.diagnostics.max_traceback_chars,
            release=load_build_config().commit_hash,
            actor=self.context.effective,
        )

    @cached_property
    def api_keys(self) -> ApiKeyService | None:
        if self.config.api_key_pepper is None:
            return None
        return ApiKeyService(
            self.config.api_key_pepper.get_secret_value(),
            uow_factory=self.uow_factory,
            permissions=self.permissions,
            actor=self.context.effective,
        )

    @cached_property
    def conversations(self) -> Conversations:
        return Conversations(self.uow_factory, self.permissions, actor=self.context.effective)

    @cached_property
    def case_forum(self) -> CaseForum:
        return CaseForum(self.uow_factory, self.permissions, actor=self.context.effective)

    @cached_property
    def submission_reviews(self) -> SubmissionReviews:
        return SubmissionReviews(
            self.viewer_queries,
            self.edits,
            self.uow_factory,
            self.permissions,
            builds=self.builds,
            actor=self.context.effective,
        )

    @cached_property
    def viewer_queries(self) -> ViewerQueries:
        return ViewerQueries(self.uow_factory, self.permissions, actor=self.context.effective)

    @cached_property
    def idempotency(self) -> IdempotencyService:
        return IdempotencyService(uow_factory=self.uow_factory, actor=self.context.effective)

    @cached_property
    def domain_events(self) -> DomainEventService:
        return DomainEventService(uow_factory=self.uow_factory, actor=self.context.effective)

    @cached_property
    def impersonation(self) -> ImpersonationService:
        return ImpersonationService(self.uow_factory, self.permissions)


def create_api_applications(
    db: DatabaseEngine, config: RuntimeConfig, resources_stack: AsyncExitStack
) -> Callable[[ActingContext], ApiApplication]:
    """Return an opener for applications with only the HTTP API's capabilities."""
    infra = Infrastructure(db, config, resources_stack, suggestion_sources=API_SOURCES)
    if config.idempotency_encryption is None:
        msg = "The API runtime requires an idempotency response-encryption keyring."
        raise RuntimeError(msg)

    def open_application(context: ActingContext) -> ApiApplication:
        services = infra.open(context)
        submissions = services.submissions
        return ApiApplication(
            favourites=FavouriteService(services.uow_factory, services.build_queries, actor=context.effective),
            saved_filters=SavedFilterService(services.uow_factory, actor=context.effective),
            collections=CollectionService(services.uow_factory, actor=context.effective),
            catalogue_reports=services.catalogue_reports,
            catalogue_exports=CatalogueExports(
                services.snapshots, services.build_embeddings, services.permissions, actor=context.effective
            ),
            account_exports=AccountExports(services.snapshots, actor=context.effective),
            impersonation=services.impersonation,
            review_history=ReviewHistory(services.uow_factory, services.permissions, context.effective),
            viewer_queries=services.viewer_queries,
            record_previews=services.records.previews,
            submission_reviews=services.submission_reviews,
            conversations=services.conversations,
            settings=services.settings,
            edits=services.edits,
            builds=services.builds,
            build_moderation=BuildModeration(
                services.uow_factory, services.permissions, services.attachments, actor=context.effective
            ),
            messages=MessageService(uow_factory=services.uow_factory),
            build_compatibility=services.build_compatibility,
            error_reports=services.error_reports,
            api_keys=services.api_keys,
            web_auth=services.web_auth,
            cli_authorization=services.cli_authorization,
            idempotency=services.idempotency,
            notifications=services.notifications,
            build_queries=services.build_queries,
            permissions=services.permissions,
            permission_admin=services.permission_admin,
            permission_epoch=infra.permission_epoch,
            answer_sharing=infra.answer_sharing,
            records=services.records.results,
            record_administration=services.records.administration,
            public_records=services.public_records,
            catalogue_stats=CatalogueStatsService(uow_factory=services.read_uow_factory),
            door_record_queries=services.door_record_queries,
            opening_records=services.opening_records,
            schematics=services.schematics,
            search=services.search,
            tags=services.tags,
            tag_review=services.tag_review,
            submission_forms=submissions.forms,
            submission_drafts=submissions.drafts,
            submission_finalization=submissions.finalization,
            submission_schematics=submissions.draft_schematics,
            submission_recalculations=submissions.recalculations,
            submission_uploads=submissions.uploads,
            submission_intake=submissions.intake,
            submission_inference=submissions.inference,
            suggestions=services.suggestions,
            media_jobs=services.enabled_media_jobs,
            published_build_media=services.published_build_media,
            minecraft_installations=services.minecraft_installations,
            minecraft_player_authorization=services.minecraft_player_authorization,
            accounts=services.accounts,
            creators=services.creators,
            versions=services.versions,
            votes=services.votes,
        )

    return open_application


def create_bot_applications(
    db: DatabaseEngine, config: RuntimeConfig, resources_stack: AsyncExitStack
) -> Callable[[ActingContext], BotApplication]:
    """Return an opener for applications with only Discord gateway capabilities."""
    infra = Infrastructure(db, config, resources_stack, suggestion_sources=BOT_SOURCES)
    summary_base_url = (
        str(config.schematics.render_public_base_url) if config.schematics.render_public_base_url else None
    )

    def open_application(context: ActingContext) -> BotApplication:
        services = infra.open(context)
        submissions = services.submissions
        return BotApplication(
            favourites=FavouriteService(services.uow_factory, services.build_queries, actor=context.effective),
            saved_filters=SavedFilterService(services.uow_factory, actor=context.effective),
            catalogue_positions=CataloguePositions(services.uow_factory),
            staged_build_edits=StagedBuildEdits(services.uow_factory, actor=context.effective),
            collections=CollectionService(services.uow_factory, actor=context.effective),
            record_previews=services.records.previews,
            impersonation=services.impersonation,
            builds=services.builds,
            build_compatibility=services.build_compatibility,
            catalogue_stats=CatalogueStatsService(uow_factory=services.read_uow_factory),
            build_moderation=BuildModeration(
                services.uow_factory, services.permissions, services.attachments, actor=context.effective
            ),
            catalogue_reports=services.catalogue_reports,
            error_reports=services.error_reports,
            build_inference=services.build_inference,
            submission_forms=submissions.forms,
            submission_drafts=submissions.drafts,
            submission_finalization=submissions.finalization,
            submission_schematics=submissions.draft_schematics,
            submission_recalculations=submissions.recalculations,
            submission_intake=submissions.intake,
            submission_uploads=submissions.uploads,
            submission_inference=submissions.inference,
            restrictions=services.restrictions,
            build_queries=services.build_queries,
            messages=MessageService(uow_factory=services.uow_factory),
            posts=PostService(uow_factory=services.uow_factory),
            permissions=services.permissions,
            permission_admin=services.permission_admin,
            permission_epoch=infra.permission_epoch,
            records=services.records.results,
            public_records=services.public_records,
            record_administration=services.records.administration,
            schematics=services.schematics,
            published_build_media=services.published_build_media,
            schematic_summaries=SchematicServiceSummaryProvider(services.schematics, public_base_url=summary_base_url),
            search=services.search,
            tags=services.tags,
            tag_review=services.tag_review,
            settings=services.settings,
            edits=services.edits,
            starboards=services.starboards,
            suggestions=services.suggestions,
            accounts=services.accounts,
            creators=services.creators,
            versions=services.versions,
            votes=services.votes,
            vote_cards=DiscordVoteCards,
            discord_reconciliation=DiscordReconciliationService(uow_factory=services.uow_factory),
            domain_events=services.domain_events,
            notifications=services.notifications,
            conversations=services.conversations,
            case_forum=services.case_forum,
            submission_reviews=services.submission_reviews,
            open_topic_bridge=partial(open_topic_bridge, config.database),
            viewer_queries=services.viewer_queries,
        )

    return open_application


def _runtime_resources(
    config: RuntimeConfig, db: DatabaseEngine | None, service: str
) -> tuple[DatabaseEngine, AsyncExitStack]:
    # Pages wait for the API's queries, and compiling took 180 ms of one that every staff page runs.
    database = db or DatabaseEngine(config.database, application_name=f"squid-{service}", jit=service != "api")
    resources_stack = AsyncExitStack()
    # Close adapters before the database so they can finish any in-flight writes.
    resources_stack.push_async_callback(database.close)
    return database, resources_stack


def create_worker_runtime(config: RuntimeConfig, db: DatabaseEngine | None = None) -> WorkerRuntime:
    """Bind worker jobs to process capabilities without opening an actor's application."""
    db, resources_stack = _runtime_resources(config, db, "worker")
    infra = Infrastructure(db, config, resources_stack)
    listener_url = config.database.listener_url
    event_wake_listener = None if listener_url is None else DomainEventWakeListener(listener_url)
    job_wake_listener = (
        None if listener_url is None else PostgresWakeListener(listener_url, channel=WORKER_JOBS_CHANNEL)
    )
    media_base_url = config.media.public_base_url or config.schematics.render_public_base_url
    queue_health = PostgresQueueHealthMonitor(db.async_session)

    def media_runner(context: ActingContext) -> MediaProcessingJobRunner:
        services = infra.open(context)
        return MediaProcessingJobRunner(
            services.media_jobs,
            infra.artifacts,
            services.media_processing,
            working_directory=config.media.working_directory,
            attempts=media_runner,
            actor=context.effective,
        )

    def build_media(context: ActingContext) -> BuildMediaWorker:
        services = infra.open(context)
        return BuildMediaWorker(
            services.media_processing,
            str(media_base_url),
            artifacts=infra.artifacts,
            read_embeds=infra.discord_rest_client is not None,
            fetch=BuildImageSourceFetcher(services.uow_factory, infra.discord_rest_client).fetch_source,
            look_up_video=look_up_bilibili_video,
            previews=infra.media_processor.generate_previews,
            uow_factory=services.uow_factory,
        )

    def open_application(context: ActingContext) -> WorkerApplication:
        services = infra.open(context)
        submissions = services.submissions

        async def purge_edit_outcomes() -> int:
            async with services.uow_factory() as uow:
                removed = await uow.edits.purge_expired(now=Instant.now())
                await uow.commit()
            return removed

        return WorkerApplication(
            builds=services.builds,
            error_reports=services.error_reports,
            artifacts=infra.artifacts,
            votes=services.votes,
            ballot_recounter=services.rest_ballot_recounter,
            records=services.records.computation,
            events=services.domain_events,
            notifications=services.notifications,
            conversations=services.conversations,
            submission_reviews=services.submission_reviews,
            settings=services.settings,
            schematics=services.schematics,
            schematic_jobs=services.schematic_jobs,
            schematic_renders=SchematicRenderJobService(uow_factory=services.uow_factory, actor=context.effective),
            media_cleanup=services.media_cleanup,
            submission_finalization=submissions.finalization_worker,
            embeddings=services.build_embeddings,
            search_embeddings=services.search_embeddings,
            refresh_search_index=partial(refresh_search_index, services.uow_factory, actor=context.effective),
            purge_idempotency=services.idempotency.purge_expired,
            purge_edit_outcomes=purge_edit_outcomes,
            purge_work_activity=partial(purge_work_activity, services.uow_factory, actor=context.effective),
            purge_web_sessions=partial(purge_web_sessions, services.uow_factory, actor=context.effective),
            fill_discord_usernames=partial(
                fill_discord_usernames, services.uow_factory, infra.discord_directory, actor=context.effective
            ),
            submission_drafts=submissions.drafts,
            submission_schematics=submissions.draft_schematics,
            submission_inference=submissions.inference,
        )

    return WorkerRuntime(
        open_application,
        resources_stack.aclose,
        db.ping,
        db.check_readiness,
        record_queue_health=queue_health.record,
        event_wake_listener=event_wake_listener,
        job_wake_listener=job_wake_listener,
        open_topic_bridge=partial(open_topic_bridge, config.database),
        media_runner=media_runner if config.media.enabled else None,
        build_media=build_media if config.media.enabled and media_base_url is not None else None,
    )


def _create_runtime[AppT](
    config: RuntimeConfig,
    application_factory: Callable[[DatabaseEngine, RuntimeConfig, AsyncExitStack], Callable[[ActingContext], AppT]],
    db: DatabaseEngine | None,
    service: str,
) -> ApplicationRuntime[AppT]:
    """Create a runtime that closes its adapters and then its database, including a supplied database."""
    database, resources_stack = _runtime_resources(config, db, service)
    open_application = application_factory(database, config, resources_stack)
    return ApplicationRuntime(open_application, resources_stack.aclose, database.ping, database.check_readiness)


def create_api_runtime(config: RuntimeConfig, db: DatabaseEngine | None = None) -> ApplicationRuntime[ApiApplication]:
    """Create process-owned API infrastructure and services."""
    return _create_runtime(config, create_api_applications, db, "api")


def create_bot_runtime(config: RuntimeConfig, db: DatabaseEngine | None = None) -> ApplicationRuntime[BotApplication]:
    """Create process-owned Discord infrastructure and services."""
    return _create_runtime(config, create_bot_applications, db, "bot")
