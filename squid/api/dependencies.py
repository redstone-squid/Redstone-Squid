"""Named Litestar dependencies shared by versioned routes."""

from typing import cast

from litestar import Request
from litestar.di import NamedDependency, Provide
from litestar.params import SkipValidation

from squid.api.security import ANONYMOUS, Caller, current_caller
from squid.core.accounts.application import AccountService
from squid.core.actors import ActingContext
from squid.core.auth.application.web import WebSessionService
from squid.core.builds.application import BuildQueryService, BuildService
from squid.core.catalogue.application import CatalogueStatsService
from squid.core.diagnostics.application import ErrorReportService
from squid.core.door_ranges.application.publication import RangePublicationService
from squid.core.errors import ServiceUnavailableError
from squid.core.media.errors import DraftMediaUnavailableError
from squid.core.minecraft_auth.application import InstallationCredentialService, PlayerAuthorizationService
from squid.core.notifications import NotificationService
from squid.core.permissions.application import PermissionAdministrationService, PermissionService
from squid.core.records.application import PublicRecordQueryService, RecordAdministrationService, RecordService
from squid.core.schematics.application import SchematicService
from squid.core.search.application import SearchService
from squid.core.submissions.application import DraftAttachmentService, draft_attachment_service
from squid.core.suggestions.application import SuggestionService
from squid.core.tags.application import TagService
from squid.core.versions.application.services import VersionService
from squid.core.voting.application import VoteService
from squid.runtime import ApiApplication, ApplicationRuntime


async def get_application(request: Request) -> ApiApplication:
    """Return the application acting for this request's authenticated caller."""
    runtime = cast(ApplicationRuntime[ApiApplication], request.app.state.runtime)
    context = request.state.get("acting_context")
    return runtime.open(context if isinstance(context, ActingContext) else ANONYMOUS.context())


Application = NamedDependency[SkipValidation[ApiApplication]]


def get_builds(application: Application) -> BuildService:
    return application.builds


def get_build_queries(application: Application) -> BuildQueryService:
    return application.build_queries


def get_records(application: Application) -> RecordService:
    return application.records


def get_record_administration(application: Application) -> RecordAdministrationService:
    return application.record_administration


def get_permission_admin(application: Application) -> PermissionAdministrationService:
    return application.permission_admin


def get_range_publication(application: Application) -> RangePublicationService:
    return application.range_publication


def get_public_records(application: Application) -> PublicRecordQueryService:
    return application.public_records


def get_catalogue_stats(application: Application) -> CatalogueStatsService:
    return application.catalogue_stats


def get_notifications(application: Application) -> NotificationService:
    return application.notifications


def get_schematics(application: Application) -> SchematicService:
    return application.schematics


def get_search(application: Application) -> SearchService:
    return application.search


def get_suggestions(application: Application) -> SuggestionService:
    return application.suggestions


def get_tags(application: Application) -> TagService:
    return application.tags


def get_accounts(application: Application) -> AccountService:
    return application.accounts


def get_versions(application: Application) -> VersionService:
    return application.versions


def get_votes(application: Application) -> VoteService:
    return application.votes


def get_web_auth(application: Application) -> WebSessionService | None:
    return application.web_auth


def get_permissions(application: Application) -> PermissionService:
    return application.permissions


def get_error_reports(application: Application) -> ErrorReportService:
    return application.error_reports


def get_minecraft_installations(application: Application) -> InstallationCredentialService:
    service = application.minecraft_installations
    if service is None:
        raise ServiceUnavailableError(resource="minecraft_auth")
    return service


def get_minecraft_player_authorization(application: Application) -> PlayerAuthorizationService:
    service = application.minecraft_player_authorization
    if service is None:
        raise ServiceUnavailableError(resource="minecraft_auth")
    return service


async def get_draft_attachments(application: Application) -> DraftAttachmentService:
    """Return draft attachment services, or raise DraftMediaUnavailableError if media jobs are disabled."""
    attachments = draft_attachment_service(application.submission_drafts, application.media_jobs)
    if attachments is None:
        raise DraftMediaUnavailableError
    return attachments


Permissions = NamedDependency[SkipValidation[PermissionService]]
ErrorReports = NamedDependency[SkipValidation[ErrorReportService]]
DraftAttachments = NamedDependency[SkipValidation[DraftAttachmentService]]
BuildCommands = NamedDependency[SkipValidation[BuildService]]
BuildQueries = NamedDependency[SkipValidation[BuildQueryService]]
CurrentCaller = NamedDependency[SkipValidation[Caller]]
Records = NamedDependency[SkipValidation[RecordService]]
RangePublications = NamedDependency[SkipValidation[RangePublicationService]]
RecordAdministration = NamedDependency[SkipValidation[RecordAdministrationService]]
PermissionAdmin = NamedDependency[SkipValidation[PermissionAdministrationService]]
PublicRecords = NamedDependency[SkipValidation[PublicRecordQueryService]]
CatalogueStatistics = NamedDependency[SkipValidation[CatalogueStatsService]]
Notifications = NamedDependency[SkipValidation[NotificationService]]
Schematics = NamedDependency[SkipValidation[SchematicService]]
Search = NamedDependency[SkipValidation[SearchService]]
Suggestions = NamedDependency[SkipValidation[SuggestionService]]
Tags = NamedDependency[SkipValidation[TagService]]
Accounts = NamedDependency[SkipValidation[AccountService]]
Versions = NamedDependency[SkipValidation[VersionService]]
Votes = NamedDependency[SkipValidation[VoteService]]
WebAuth = NamedDependency[SkipValidation[WebSessionService | None]]
MinecraftInstallations = NamedDependency[SkipValidation[InstallationCredentialService]]
MinecraftPlayerAuthorization = NamedDependency[SkipValidation[PlayerAuthorizationService]]


def service_dependencies() -> dict[str, Provide]:
    """Bind the runtime and caller shared by every resource router."""
    return {
        "application": Provide(get_application),
        "caller": Provide(current_caller),
    }
