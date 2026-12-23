"""Open the catalogue or mixed search results for a user-selected search target."""

from collections.abc import Mapping
from enum import StrEnum
from functools import partial

from squid.bot.catalogue import CATALOGUE_PAGE_SIZE
from squid.bot.catalogue.browse import BuildBrowseScreen
from squid.bot.catalogue.search.results import SearchScreen
from squid.bot.routes import AppRequest
from squid.bot.submission.build_card import BuildCard
from squid.bot.utils.autocomplete import BotInteraction
from squid.core.catalogue.domain.baseline import display_baseline
from squid.core.search.application.parser import SearchQueryParser
from squid.core.search.domain import SearchMode, SearchRequest, SearchScope, SearchSort
from squid.core.search.domain.query import FieldExpression, NotExpression, PresenceExpression, query_leaves


class SearchTarget(StrEnum):
    """What a search looks through."""

    records = "records"
    builds = "builds"
    patterns = "patterns"
    restrictions = "restrictions"
    everything = "everything"


_SEARCH_TARGETS: dict[SearchTarget, tuple[SearchScope, str | None]] = {
    SearchTarget.records: (SearchScope.RECORDS, None),
    SearchTarget.builds: (SearchScope.BUILDS, None),
    SearchTarget.patterns: (SearchScope.METADATA, "kind:pattern"),
    SearchTarget.restrictions: (SearchScope.METADATA, "kind:restriction"),
    SearchTarget.everything: (SearchScope.ALL, None),
}


def search_target_context(interaction: BotInteraction) -> Mapping[str, str]:
    """Limit suggestions to the `scope` option, once it holds one of the choices."""
    # Discord sends whatever has been filled in so far, which may be nothing or an unfinished value.
    target = interaction.namespace.scope
    return {"scope": _SEARCH_TARGETS[SearchTarget(target)][0]} if target in SearchTarget else {}


def _targeted(target: SearchTarget, query: str) -> tuple[SearchScope, str]:
    """Resolve a target to a domain scope and the query expressing it."""
    scope, narrowing = _SEARCH_TARGETS[target]
    if narrowing is None:
        return scope, query
    if not query.strip():
        return scope, narrowing
    return scope, f"{narrowing} ({query})"


async def open_search(
    request: AppRequest,
    *,
    scope: SearchTarget | None = None,
    sort: str | None = None,
    mode: SearchMode = SearchMode.LEXICAL,
    query: str,
) -> BuildBrowseScreen | SearchScreen:
    """Open the requested search target, inferring records from criterion when scope is omitted."""
    registry = None
    if scope is None:
        registry = await request.client.current_application().search.fields()
        parsed = SearchQueryParser(registry).parse(query)
        leaves = query_leaves(parsed.expression) if parsed.expression is not None else ()
        fields = (leaf.operand if isinstance(leaf, NotExpression) else leaf for _, leaf in leaves)
        scope = (
            SearchTarget.records
            if any(
                isinstance(field, FieldExpression | PresenceExpression) and field.field.name == "criterion"
                for field in fields
            )
            else SearchTarget.builds
        )
    if scope in (SearchTarget.builds, SearchTarget.records):
        return await BuildBrowseScreen.create_search(
            request,
            query=query,
            records=scope is SearchTarget.records,
            fields=registry,
            sort=sort or "",
            mode=mode,
        )
    search_scope, targeted_query = _targeted(scope, query)
    search_request = SearchRequest(
        targeted_query,
        scope=search_scope,
        mode=mode,
        sort=SearchSort.parse(sort),
        page_size=CATALOGUE_PAGE_SIZE,
        group_by_build=True,
    )
    client = request.client
    if search_scope is not SearchScope.METADATA:
        shared = request.audience != "personal"
        application = (
            client.current_application() if shared else client.application_for(await client.actors.resolve(request))
        )
        baseline = await application.settings.effective_baseline(shared=shared)
        display_baseline.set(baseline)
    page = await client.current_application().search.search(search_request)
    return SearchScreen(
        client,
        search_request,
        page,
        load_build=lambda build_id: client.current_application().build_queries.get(build_id),
        render_build=partial(BuildCard.for_invocation, client, web_link=True),
    )
