"""Choose suggestion providers per process and bind them to one invocation."""

from collections.abc import Callable
from typing import TYPE_CHECKING

from squid.core.suggestions.application import SuggestionRegistry, SuggestionSource
from squid.core.suggestions.infrastructure.providers.documents import document_sources
from squid.core.suggestions.infrastructure.providers.guilds import guild_sources, starboard_settings
from squid.core.suggestions.infrastructure.providers.notifications import notification_sources
from squid.core.suggestions.infrastructure.providers.permissions import permission_sources
from squid.core.suggestions.infrastructure.providers.records import record_sources
from squid.core.suggestions.infrastructure.providers.search_query import search_sources
from squid.core.suggestions.infrastructure.providers.static import static_sources
from squid.core.suggestions.infrastructure.providers.tags import form_tag_sources, tag_sources
from squid.core.suggestions.infrastructure.providers.versions import form_version_sources, version_sources

if TYPE_CHECKING:
    from squid.bootstrap import Services

type SourceGroups = tuple[Callable[[Services], tuple[SuggestionSource, ...]], ...]

# Worker-side submission validation and schematic inference need the same
# enumerable form choices as clients, without the autocomplete services.
FORM_SOURCES: SourceGroups = (
    lambda services: form_tag_sources(services.suggestion_queries, services.infra.suggestion_cache),
    lambda services: form_version_sources(services.versions, services.infra.suggestion_cache),
)
API_SOURCES: SourceGroups = (
    *FORM_SOURCES,
    lambda services: tag_sources(services.suggestion_queries, services.tags, services.infra.suggestion_cache),
    lambda services: search_sources(services.search, services.suggestion_queries, services.infra.suggestion_cache),
    lambda services: document_sources(services.suggestion_queries),
    lambda _: static_sources(),
    lambda _: permission_sources(),
    lambda _: starboard_settings(),
    lambda services: notification_sources(services.notifications),
    lambda services: record_sources(services.suggestion_queries, services.accounts),
    lambda services: version_sources(services.suggestion_queries, services.infra.suggestion_cache),
)
BOT_SOURCES: SourceGroups = (
    *API_SOURCES,
    lambda services: guild_sources(services.starboards, services.permission_admin),
)


def build_registry(services: Services, groups: SourceGroups) -> SuggestionRegistry:
    return SuggestionRegistry.of(source for group in groups for source in group(services))
