"""Canonical build catalogue, review, and schematic workspace."""

from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from functools import partial
from typing import Any, Literal, Self, cast, override
from urllib.parse import urlencode
from uuid import UUID, uuid4

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.app import RedstoneSquid
from squid.bot.catalogue import CATALOGUE_PAGE_SIZE, MAX_CATALOGUE_PAGE_SIZE, build
from squid.bot.catalogue.build_feedback import report_action, versions_action
from squid.bot.catalogue.build_label import build_label, build_reference, build_subtitle
from squid.bot.catalogue.build_records import BuildRecordsScreen
from squid.bot.catalogue.build_review import BuildReview
from squid.bot.catalogue.discovery import similar_builds
from squid.bot.catalogue.record_browser import record_browser
from squid.bot.catalogue.records import RecordsScreen
from squid.bot.catalogue.rows import RECORD_MARKER, build_row
from squid.bot.catalogue.save_build import SaveBuildScreen
from squid.bot.catalogue.schematics.tools import BuildSchematics
from squid.bot.catalogue.search.clauses import CatalogueQuery
from squid.bot.catalogue.search.filters import CatalogueSearch, GuidedSearch
from squid.bot.catalogue.search.help import search_help
from squid.bot.catalogue.search.labels import filter_label
from squid.bot.catalogue.search.results import SearchScreen
from squid.bot.edit_controller import EditController
from squid.bot.follows import follow_control
from squid.bot.routes import AppNode, AppRequest, AppRoutes, ScreenUnavailable
from squid.bot.submission.build_card import BuildCard, CardRenderer
from squid.bot.submission.ui.lineage import BuildLineage
from squid.bot.ui import tr, truncate_display_text
from squid.bot.utils.permissions import Grants
from squid.core.accounts.models import CataloguePreference
from squid.core.actors import ActingContext, Actor
from squid.core.builds.application import BuildListSort
from squid.core.builds.application.queries import CatalogueBuildRow
from squid.core.builds.domain import BuildStatus, Credit, CreditRole
from squid.core.builds.domain.models import EMPTY_BUILD_FILTERS, BuildListFilters
from squid.core.builds.models import Build
from squid.core.catalogue.domain.baseline import display_baseline
from squid.core.collections.listing_filters import BuildsFilter
from squid.core.collections.saved_filters import SavedFilterDetail
from squid.core.concurrency import task_group
from squid.core.notifications.domain import SubscriptionKind, SubscriptionTarget
from squid.core.pagination import PageCursor, PageSelector
from squid.core.permissions.domain.catalogue import (
    BUILD_SUBMISSION_APPROVE,
    BUILD_SUBMISSION_CREATE,
    BUILD_SUBMISSION_EDIT,
    BUILD_SUBMISSION_REJECT,
    BUILD_SUBMISSION_VIEW_PENDING,
    RECORD_ENTRY_INSPECT,
    RECORD_ENTRY_REBUILD,
)
from squid.core.records.application.read_models import PublicRecordSummary, RecordListFilters
from squid.core.records.domain import RecordCriterion, RecordVersionShortcut
from squid.core.search.application.completion import render_value
from squid.core.search.application.fields import DEFAULT_FIELD_REGISTRY, FieldRegistry
from squid.core.search.application.parser import QuerySyntaxError, SearchQueryParser, tag_filter
from squid.core.search.application.positions import CataloguePosition
from squid.core.search.application.results import RecordDocumentKey
from squid.core.search.domain import RecordQuery, SearchMode, SearchRequest, SearchResultAnchor, SearchScope, SearchSort
from squid.core.search.domain.query import (
    ACCOUNT_ID_STORAGE,
    BooleanExpression,
    BooleanOperator,
    FieldExpression,
    NotExpression,
    QueryExpression,
    query_leaves,
)
from squid.core.vocabulary import CREDIT_ROLES, RECORD_CRITERIA, VERSION_SCOPES
from squid_i18n import Text, inline_code
from squid_reactivity.topics import Topic, TopicBus
from squid_ui.ext.discord import Cancelled, ChoiceEvent, Completed, OutsiderPress, ResponseSpec, Screen, SessionSpec
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.routing import RouteRef

type RefreshPosts = Callable[[int], Awaitable[None]]

router = AppRoutes()


@dataclass(frozen=True)
class _AppliedFilter:
    saved: SavedFilterDetail
    browser: (
        widgets.Browser[CatalogueBuildRow, ComponentsV2Target, AppRequest]
        | widgets.Browser[PublicRecordSummary, ComponentsV2Target, AppRequest]
    )


class _BuildSource(ui.sources.OffsetSource[CatalogueBuildRow]):
    def __init__(
        self,
        client: RedstoneSquid,
        statuses: frozenset[BuildStatus],
        actor: Callable[[], Awaitable[Actor]],
        *,
        filters: BuildListFilters = EMPTY_BUILD_FILTERS,
        sort: BuildListSort = BuildListSort.ID,
    ) -> None:
        self._filters = filters
        self._sort = sort
        self._actor = actor
        self._client = client
        self._statuses = statuses

    @override
    async def read(self, offset: int, limit: int) -> ui.sources.Slice[CatalogueBuildRow]:
        application = (
            self._client.application_for(await self._actor())
            if BuildStatus.PENDING in self._statuses
            else self._client.current_application()
        )
        page = await application.build_queries.list_catalogue_rows(
            statuses=self._statuses,
            filters=self._filters,
            sort=self._sort,
            selector=PageSelector(offset=offset),
            page_size=limit,
        )
        return ui.sources.Slice(page.items, page.total)


class _NeighbourBuildSource:
    """An ID-addressed build context for direct links and related-build screens."""

    capabilities = ui.sources.SourceCapabilities(backward=True)

    def __init__(self, client: RedstoneSquid, statuses: frozenset[BuildStatus]) -> None:
        self._client = client
        self.statuses = statuses

    def initial(self, build: Build) -> ui.sources.Batch[Build]:
        key = str(build.id)
        return ui.sources.Batch(
            ui.sources.Position(key),
            (build,),
            previous=ui.sources.Position(key, direction=ui.sources.Direction.BACKWARD),
            next=ui.sources.Position(key, direction=ui.sources.Direction.FORWARD),
        )

    async def fetch(self, position: ui.sources.Position, fetch_size: int) -> ui.sources.Batch[Build]:
        assert position.anchor is not None
        build_id = int(position.anchor)
        queries = self._client.current_application().build_queries
        if position.direction is ui.sources.Direction.AROUND:
            build = await queries.get(build_id)
            if build is None or build.submission_status not in self.statuses:
                return ui.sources.Batch(ui.sources.Position(), ())
            return self.initial(build)
        # Under the ID sort a build's ID is its sort key, so positions can stay plain build IDs.
        backward = position.direction is ui.sources.Direction.BACKWARD
        page = await queries.list_page(
            statuses=self.statuses,
            sort=BuildListSort.ID,
            selector=PageSelector(cursor=PageCursor(BuildListSort.ID, build_id, build_id, backward=backward)),
            page_size=fetch_size,
        )
        prev = page.prev.cursor if page.prev is not None else None
        next_ = page.next.cursor if page.next is not None else None
        return ui.sources.Batch(
            ui.sources.Position(str(page.items[0].id) if page.items else None),
            page.items,
            previous=None
            if prev is None
            else ui.sources.Position(str(prev.id), direction=ui.sources.Direction.BACKWARD),
            next=None if next_ is None else ui.sources.Position(str(next_.id), direction=ui.sources.Direction.FORWARD),
        )


def _catalogue_actions(view: build.View) -> Iterator[build.Action]:
    if not view.approved:
        return
    yield ui.action(
        tr(t"build-records-action = Records"),
        BuildRecordsScreen.open.bind(build_id=view.id),
        key="records",
    )
    yield ui.action(
        tr(t"build-save-action = Save"),
        SaveBuildScreen.open.bind(build_id=view.id),
        key="save",
    )
    yield ui.action(
        tr(t"build-similar-action = Similar builds"),
        similar_builds.bind(build_id=view.id),
        key="similar",
    )


class _BuildDetail(ui.Component[ComponentsV2Target, AppRequest]):
    """Show one build and refresh its card when the build topic changes.

    Given only an ID, load the build on first render. A supplied build appears immediately.
    """

    def __init__(
        self,
        source: Build | int,
        *,
        changes: Topic,
        personal: bool,
        statuses: frozenset[BuildStatus],
        client: RedstoneSquid,
        actor: Callable[[], Awaitable[Actor]],
        render_build: CardRenderer,
        grants: Grants,
        actor_account_id: int | None,
        refresh_posts: RefreshPosts,
    ) -> None:
        if isinstance(source, int):
            build_id, seed = source, None
        else:
            assert source.id is not None
            build_id, seed = source.id, source
        self._changes = changes
        self._statuses = statuses
        self._build_id = build_id
        self._seed: Build | None = seed
        self._client = client
        self._render_build = render_build
        self._refresh_posts = refresh_posts

        self.review = partial(
            BuildReview, EditController(client, actor, self._refresh_review), grants, actor_account_id
        )
        self.contribute(build.reading, _catalogue_actions)
        self.install(
            partial(BuildSchematics, build_id, client=client, grants=grants, personal=personal),
            partial(BuildLineage, self.projection, client=client, grants=grants),
            self.review,
        )
        self.contribute(build.related, versions_action)
        self.contribute(build.flags, report_action)

    @ui.resource(pending=ui.resources.PendingMode.ATOMIC)
    async def projection(self) -> build.View | None:
        self._changes.watch()
        model, self._seed = self._seed, None
        application = self._client.current_application()
        if model is None:
            model = await application.build_queries.get(self._build_id)
        if model is None or model.submission_status not in self._statuses:
            return None
        async with task_group() as tasks:
            schematic = (
                tasks.start_soon(application.schematics.featured_for_build, self._build_id)
                if application.schematics.available
                else None
            )
            owners = await application.accounts.credit_owners(self._build_id) if model.credits else {}
        has_schematic = schematic is not None and schematic.return_value is not None
        return build.View(model, self._render_build(model), has_schematic, owners)

    @override
    def render(self) -> ui.DocumentLike[ComponentsV2Target, AppRequest]:
        projection = self.projection.latest_ready
        if projection is None:
            return (ui.note(tr(t"search-build-load-failed = Could not load this build.")),)
        if projection.value is None:
            return (ui.note(tr(t"build-search-build-unavailable = That build is no longer available.")),)
        view = projection.value
        review = ui.use(self.review)
        if review.decision is not None:
            return (view.card, review.decision)
        nodes: list[AppNode] = [view.card]
        if view.build.credits:
            nodes.append(credit_choices(view.build.credits, view.owners))
        actions = self._actions(build.main_row, view)
        more: list[ui.semantic.ActionGroup[AppRequest]] = []
        if view.approved:
            more = [ui.action_group(*self._actions((point,), view)) for point in build.more]
        else:
            actions.extend(self._actions(build.more, view))
        if actions or any(group.controls for group in more):
            nodes.append(
                ui.actions(*actions, more=more, key="build-actions", overflow=ui.semantic.ControlOverflow.WRAP)
            )
        # Approving or rejecting is the card's only reversible edit, so Undo appears after one.
        edits = review.edits
        if edits.undoable or edits.redoable or edits.refresh_failed:
            nodes.extend(edits.controls())
        nodes.extend(content for section in ui.use(build.sections) if (content := section(view)) is not None)
        return nodes

    @staticmethod
    def _actions(points: Sequence[ui.ExtensionPoint[build.ActionGroup]], view: build.View) -> list[build.Action]:
        return [action for point in points for group in ui.use(point) for action in group(view)]

    async def _refresh_review(self) -> None:
        self.projection.invalidate()
        await self._refresh_posts(self._build_id)


class BuildBrowseScreen(Screen[None, Any, RedstoneSquid]):
    """A live build workspace that ends when replaced or timed out."""

    # Expanded filters, a populated build with tools, and search help can each
    # need their own message. Keep all three available while browsing.
    policy = ResponseSpec(
        audience="personal",
        timeout=300,
        live_updates=True,
        session=SessionSpec("build-browse"),
        max_messages=3,
    )

    _results: SearchScreen | None = ui.state(None, opaque=True)
    _show_search_help: bool = ui.state(False)
    _search_fields: FieldRegistry = ui.state(DEFAULT_FIELD_REGISTRY, opaque=True)
    _query_on_entry: CatalogueQuery = ui.state()
    _guided: GuidedSearch | None = ui.state(None, opaque=True)
    _applied: _AppliedFilter | None = ui.state(None, opaque=True)
    """The saved filter listed in place of the search, which stays as it was underneath."""
    _selected: widgets.Browser[Build, ComponentsV2Target, AppRequest] | None = ui.state(None, opaque=True)

    def __init__(
        self,
        client: RedstoneSquid,
        actor: Callable[[], Awaitable[Actor]],
        *,
        topics: TopicBus,
        personal: bool,
        initial_build: Build | None = None,
        render_build: CardRenderer,
        grants: Grants,
        actor_account_id: int | None,
        refresh_posts: RefreshPosts,
        record_tools: RecordsScreen | None = None,
        initial_records: bool = False,
        saved_filters: Sequence[SavedFilterDetail] = (),
    ) -> None:
        self._saved_filters = {str(saved.id): saved for saved in saved_filters}
        self._help_panels = {
            scope: search_help(records=scope is SearchScope.RECORDS, apply_example=self._apply_search_example)
            for scope in (SearchScope.BUILDS, SearchScope.RECORDS)
        }
        self._client = client
        self._position_id = uuid4()
        self._views = widgets.Tabs[ComponentsV2Target, AppRequest](
            (
                widgets.Tab("builds", tr(t"build-browse-all-builds = Builds"), self._view_content),
                widgets.Tab("records", tr(t"build-browse-records = Records"), self._view_content),
                record_tools is not None
                and widgets.Tab("tools", tr(t"build-browse-record-tools = Record tools"), self._view_content),
            ),
            key="catalogue-views",
            initial="records" if initial_records else "builds",
            layout=self._layout,
            on_change=self._view_changed,
        )
        self._searches = {
            SearchScope.BUILDS: CatalogueSearch(CatalogueQuery()),
            SearchScope.RECORDS: CatalogueSearch(CatalogueQuery(RecordQuery(None, ""))),
        }
        self._query_on_entry = self._search.query
        self._records = {
            version: record_browser(client, self._open_holder, filters=RecordListFilters(version_scope=version))
            for version in RecordVersionShortcut
        }
        self._record_tools = record_tools
        if record_tools is not None:
            record_tools.open_build = self._open_holder
        self._topics = topics
        self._actor = actor
        self._initial_build = initial_build
        self._render_build = render_build
        self.grants = grants
        self._actor_account_id = actor_account_id
        self._refresh_posts = refresh_posts
        self._personal = personal
        statuses = {BuildStatus.APPROVED}
        if personal and BUILD_SUBMISSION_VIEW_PENDING in grants:
            statuses.add(BuildStatus.PENDING)
        self._statuses = frozenset(statuses)
        self._browser = self._build_browser(
            _BuildSource(client, self._statuses, actor),
            key="builds",
            empty=tr(t"build-list-empty = No builds are available."),
            # `_BuildSource` uses the default listing order: highest, so newest, build ID first.
            chronology=ui.sources.Chronology.NEWEST_FIRST,
        )

    def _build_browser(
        self, source: _BuildSource, *, key: str, empty: Text, chronology: ui.sources.Chronology | None
    ) -> widgets.Browser[CatalogueBuildRow, ComponentsV2Target, AppRequest]:
        return widgets.Browser(
            source,
            key=key,
            identity=lambda build: str(build.id),
            label=_build_label,
            summary=_build_summary,
            emoji=lambda build: RECORD_MARKER if build.holds_record else None,
            detail=self._detail,
            refresh_on_back=True,
            pagination=ui.pages.numbered(size=CATALOGUE_PAGE_SIZE, adjustable=True, maximum=MAX_CATALOGUE_PAGE_SIZE),
            title=tr(t"bot-submission-build-browse-build-catalogue = Build catalogue"),
            empty=empty,
            chronology=chronology,
        )

    @classmethod
    async def create(
        cls,
        request: AppRequest,
        *,
        restore_preferences: bool = True,
        initial_records: bool = False,
    ) -> Self:
        """Build the catalogue with the requesting user's grants.

        Args:
            initial_records: Start on the records instead of the build list.
        """
        subject = await request.client.actors.resolve(request)
        application = request.client.application_for(subject)
        personal = request.interaction is not None and request.audience != "public"
        async with task_group() as tasks:
            baseline = tasks.create_task(application.settings.effective_baseline(shared=not personal))
            preferences = (
                tasks.start_soon(application.accounts.catalogue_preferences)
                if personal and restore_preferences and subject.account_id is not None
                else None
            )
            saved_filters = (
                tasks.start_soon(application.saved_filters.list)
                if personal and subject.account_id is not None
                else None
            )
            grants = await Grants.load(
                request,
                BUILD_SUBMISSION_VIEW_PENDING,
                BUILD_SUBMISSION_APPROVE,
                BUILD_SUBMISSION_CREATE,
                BUILD_SUBMISSION_REJECT,
                BUILD_SUBMISSION_EDIT,
                RECORD_ENTRY_INSPECT,
                RECORD_ENTRY_REBUILD,
                subject=subject,
            )
        # The screen and its child renders inherit this task's display context.
        display_baseline.set(baseline.return_value)

        async def refresh_posts(build_id: int) -> None:
            await request.client.refresh_posts("build", str(build_id))

        record_tools = (
            RecordsScreen(request.client, grants=grants)
            if personal
            and subject.guild_id is not None
            and (RECORD_ENTRY_INSPECT in grants or RECORD_ENTRY_REBUILD in grants)
            else None
        )

        screen = cls(
            request.client,
            lambda: request.client.actors.resolve(request, refresh=True),
            personal=personal,
            topics=request.client.topic_bus,
            render_build=partial(BuildCard.for_invocation, request.client, web_link=True),
            grants=grants,
            actor_account_id=subject.account_id,
            refresh_posts=refresh_posts,
            record_tools=record_tools,
            initial_records=initial_records,
            saved_filters=saved_filters.return_value if saved_filters is not None else (),
        )
        if preferences is not None and preferences.return_value:
            await screen._restore_preferences(preferences.return_value)
        return screen

    async def _restore_preferences(self, preferences: Sequence[CataloguePreference]) -> None:
        if any(preference.filters or preference.sort for preference in preferences):
            self._search_fields = await self._client.current_application().search.fields()
        for preference in preferences:
            scope = SearchScope(preference.scope)
            parser = SearchQueryParser(self._search_fields, scope=scope)
            try:
                query = CatalogueQuery.from_text(parser, preference.filters, typed=False)
            except QuerySyntaxError:
                # A field may have been retired since this preference was saved.
                query = CatalogueQuery.from_text(parser, "", typed=False)
            field = parser.registry.resolve(preference.sort.removeprefix("-"))
            self._searches[scope].apply(query, preference.sort if field is not None and field.supports_sort else "")
        self._query_on_entry = self._search.query
        if self._search.query.text or self._search.sort:
            await self._run_search(self._search.query, self._search.sort, registry=self._search_fields)

    async def _save_preferences(self) -> None:
        if self._actor_account_id is not None:
            await self._client.application_for(await self._actor()).accounts.save_catalogue_preference(
                scope=self._search_scope,
                filters=self._search.query.preference_filters(self._search_parser),
                sort=self._search.sort,
            )

    @classmethod
    async def create_search(
        cls,
        request: AppRequest,
        *,
        query: str,
        records: bool = False,
        sort: str = "",
        mode: SearchMode = SearchMode.LEXICAL,
        typed: bool = True,
        fields: FieldRegistry | None = None,
    ) -> Self:
        """Open search results in the catalogue.

        A typed query keeps its spelling in the summary; otherwise each filter is described.
        """
        async with task_group() as tasks:
            registry = tasks.start_soon(request.client.current_application().search.fields) if fields is None else None
            screen = await cls.create(request, initial_records=records, restore_preferences=False)
        if registry is not None:
            fields = registry.return_value
        assert fields is not None
        screen._search_fields = fields
        screen._search.mode = mode
        await screen._run_search(
            CatalogueQuery.from_text(screen._search_parser, query, typed=typed), sort, registry=screen._search_fields
        )
        return screen

    @router.route("/builds")
    @classmethod
    async def open_index(cls, request: AppRequest) -> Self:
        """Open the catalogue at its build list."""
        return await cls.create(request)

    @router.route("/creators/{public_id}/builds")
    @classmethod
    async def open_creator_builds(cls, request: AppRequest, public_id: UUID) -> Self:
        """Open the catalogue at the builds credited to one creator."""
        return await cls.create_search(request, query=f"creator:{public_id}", typed=False)

    @router.route("/tags/{tag_id}/builds")
    @classmethod
    async def open_tag_builds(cls, request: AppRequest, tag_id: int) -> Self:
        """Open the catalogue at the builds carrying one published tag."""
        tag = await request.client.current_application().tags.public_definition(tag_id)
        if tag is None:
            raise ScreenUnavailable(tr(t"navigation-tag-unavailable = That tag is unavailable."))
        query = tag_filter(tag.semantic_kind, tag.authority, tag.display_name)
        return await cls.create_search(request, query=query, typed=False)

    @router.route("/builds/{build_id}")
    @classmethod
    async def open_detail(cls, request: AppRequest, build_id: int) -> Self:
        """Open one build, unless it does not exist or the opener may not see it while pending."""
        async with task_group() as tasks:
            loaded = tasks.start_soon(request.client.current_application().build_queries.get, build_id)
            screen = await cls.create(request, restore_preferences=False)
        build = loaded.return_value
        if build is None or build.submission_status not in screen._statuses:
            raise ScreenUnavailable(tr(t"navigation-build-unavailable = That build is unavailable."))
        screen._initial_build = build
        return screen

    @router.route("/catalogue/{position_id}")
    @classmethod
    async def open_position(cls, request: AppRequest, position_id: UUID) -> Self:
        """Open the catalogue where an expired one was, or at its start once that is forgotten."""
        position = await request.client.current_application().catalogue_positions.get(position_id)
        if position is None:
            return await cls.create(request)
        screen = await cls.create(request, restore_preferences=False, initial_records=position.tab == "records")
        await screen._restore_position(position)
        return screen

    @override
    def resume_at(self) -> RouteRef:
        position = self._position
        if position == CataloguePosition():
            return BuildBrowseScreen.open_index.bind()
        if position.build_id is not None and position == CataloguePosition(build_id=position.build_id):
            return BuildBrowseScreen.open_detail.bind(build_id=position.build_id)
        return BuildBrowseScreen.open_position.bind(position_id=self._position_id)

    @override
    async def on_close(self, outcome: Completed[None] | Cancelled) -> None:
        if self.expired and self.resume_at() == BuildBrowseScreen.open_position.bind(position_id=self._position_id):
            # Nobody's invocation is active when a screen expires.
            application = self._client.open(ActingContext.worker("discord.catalogue-positions"))
            await application.catalogue_positions.save(self._position_id, self._position)

    @property
    def _listing(self) -> widgets.BrowseSession[Any] | None:
        """The list this view shows, under any build opened over it."""
        if self._mode == "tools":
            return None
        if self._applied is not None:
            return self._applied.browser.session
        if self._results is not None:
            return self._results.listing
        return (self._record_browser or self._browser).session

    @property
    def _position(self) -> CataloguePosition:
        opened = self._selected.opened if self._selected is not None else None
        build_id = opened.id if opened is not None else None
        if (listing := self._listing) is None:
            return CataloguePosition(tab="tools", build_id=build_id)
        applied = self._applied
        search = self._search if applied is None else CatalogueSearch(CatalogueQuery())
        return CataloguePosition(
            tab=self._mode,
            query=search.query.text,
            typed=search.query.source is not None,
            sort=search.sort,
            mode=search.mode,
            saved_filter_id=applied.saved.id if applied is not None else None,
            page=listing.page or 1,
            page_size=listing.page_size if listing.page_size != CATALOGUE_PAGE_SIZE else None,
            item=listing.focus,
            build_id=build_id,
        )

    async def _restore_position(self, position: CataloguePosition) -> None:
        """Return to a position as far as the reader and the catalogue still allow."""
        if position.tab == "tools":
            if self._record_tools is not None:
                self._views.focus("tools")
        elif (saved := self._saved_filters.get(str(position.saved_filter_id))) is not None:
            await self._apply_saved_filter(saved)
        elif position.query or position.sort:
            self._search_fields = await self._client.current_application().search.fields()
            self._search.mode = position.mode
            try:
                query = CatalogueQuery.from_text(self._search_parser, position.query, typed=position.typed)
            except QuerySyntaxError:
                # A field may have been retired since.
                return
            await self._run_search(query, position.sort)
        if (listing := self._listing) is not None and position.saved_filter_id == (
            self._applied.saved.id if self._applied is not None else None
        ):
            size = position.page_size or CATALOGUE_PAGE_SIZE
            if position.page > 1 or size != listing.page_size:
                listing.go_to_page(position.page, size=size)
            if listing.operation is not None:
                await listing.operation.resolve()
            if position.item is not None:
                listing.open(position.item)
        if position.build_id is not None:
            await self._select(position.build_id)

    @override
    async def answer_outsider(self, request: AppRequest, press: OutsiderPress) -> Self:
        """Give someone else a catalogue of their own, at the build they picked or this one's place.

        Their copy keeps this catalogue's tab and search. A build they cannot see, such as a
        pending one, leaves them at that search instead.
        """
        match press:
            case OutsiderPress(key="builds.open", values=(picked,)):
                build_id = int(picked)
            case OutsiderPress(key="search.open", values=(hit,)) if hit.startswith("build:"):
                build_id = int(hit.removeprefix("build:"))
            case _:
                focus = self._search_focus()
                build_id = int(focus.source_id) if focus is not None and focus.resource_kind == "build" else None
        if build_id is not None:
            with suppress(ScreenUnavailable):
                return await self.open_detail(request, build_id)
        copy = await self.create(request, restore_preferences=False, initial_records=self._mode == "records")
        search = self._search
        if search.query.parsed.expression is not None or search.sort:
            copy._search_fields = self._search_fields
            copy._search.mode = search.mode
            await copy._run_search(search.query, search.sort, registry=self._search_fields)
        return copy

    @override
    async def on_load(self) -> None:
        if self._initial_build is not None:
            await self._show_build(self._initial_build)
            self._initial_build = None
        elif self._results is None:
            # The command has already acknowledged the interaction. Send the first page
            # (or its retry control) without a loading message followed by an edit.
            operation = (self._record_browser or self._browser).session.operation
            if operation is not None:
                await operation.resolve()

    @property
    def _mode(self) -> Literal["builds", "records", "tools"]:
        return cast(Literal["builds", "records", "tools"], self._views.machine_state.selected)

    @override
    def render(self) -> tuple[AppNode, ...]:
        return (self._views,)

    def _layout(self, views: widgets.TabsControls[ComponentsV2Target, AppRequest]) -> tuple[AppNode, ...]:
        return (self._workspace_controls(views), *views.content)

    def _view_content(self) -> tuple[AppNode, ...]:
        if self._mode == "tools" and self._record_tools is not None:
            # A build opened from Record tools replaces them until its Back returns there.
            return (self._selected or self._record_tools,)
        nodes = self._find_nodes()
        if self._show_search_help:
            nodes.append(self._help_panels[self._search_scope])
            nodes.append(
                ui.actions(
                    ui.action(
                        tr(t"catalogue-search-help-close = Close help"), self._toggle_search_help, key="close-help"
                    ),
                    key="help-actions",
                    overflow="menu",
                )
            )
        if self._selected is not None:
            nodes.append(self._selected)
        elif self._applied is not None:
            nodes.append(self._applied.browser)
        elif self._results is not None:
            nodes.append(self._results)
        else:
            nodes.append(self._record_browser or self._browser)
        return tuple(nodes)

    @property
    def _record_browser(self) -> widgets.Browser[PublicRecordSummary, ComponentsV2Target, AppRequest] | None:
        if self._mode != "records":
            return None
        expression = self._search.query.parsed.expression
        version = (
            expression.value
            if isinstance(expression, FieldExpression) and isinstance(expression.value, RecordVersionShortcut)
            else RecordVersionShortcut.ALL_TIME
        )
        return self._records[version]

    def _workspace_controls(self, views: widgets.TabsControls[ComponentsV2Target, AppRequest]) -> AppNode:
        browse_url = None
        if self._client.notification_site_url and self._applied is not None and self._selected is None:
            browse_url = f"{self._client.notification_site_url}/me/filters/{self._applied.saved.id}/open"
        elif self._client.notification_site_url and self._mode != "tools" and self._selected is None:
            path = "/builds"
            query_text = self._search.query.text
            if self._mode == "records":
                query_text = self._search.query.effective_query(self._search_parser).normalized
            if query_text:
                query = urlencode({"type": self._mode, "q": query_text})
                path = f"/search?{query}"
            browse_url = self._client.notification_site_url + path

        return ui.actions(
            *(views.select(tab.key) for tab in views.machine.tabs),
            ui.form_trigger(
                tr(t"bot-submission-build-browse-open-by-id = Open by ID"),
                _OpenBuildForm().spec(),
                key="open-id",
                on_submit=self._open_id,
            ),
            self._mode == "builds"
            and self._selected is None
            and self._applied is None
            and self._search.mode is SearchMode.LEXICAL
            and 0 < len(self._search.query.text.strip()) <= 400
            and follow_control(
                SubscriptionTarget(SubscriptionKind.BUILD_SEARCH, search_query=self._search.query.text.strip())
            ),
            browse_url is not None
            and len(browse_url) <= 512
            and ui.link(tr(t"build-browse-web = Browse on web"), browse_url, key="browse-web"),
            key="catalogue-views",
            overflow=ui.semantic.ControlOverflow.WRAP,
        )

    async def _view_changed(self, event: widgets.TransitionEvent[widgets.TabsState, AppRequest]) -> None:
        await self._switched(event.previous.selected, event.source)

    async def _switched(self, previous: str, event: ui.ActionEvent[AppRequest]) -> None:
        """Carry shared filters over from the view just left and show the new one from its list."""
        if previous != "tools":
            # Visiting or sorting a tab must leave the other tab's saved filters intact.
            left = self._searches[SearchScope.RECORDS if previous == "records" else SearchScope.BUILDS]
            if left.query != self._query_on_entry:
                scope = SearchScope.RECORDS if previous == "builds" else SearchScope.BUILDS
                other = self._searches[scope]
                parser = SearchQueryParser(self._search_fields, scope=scope)
                other.apply(other.query.with_shared_from(parser, left.query), other.sort)
        self._results = None
        self._selected = None
        self._applied = None
        if self._mode != "tools":
            expanded = self._guided is not None
            self._guided = None
            self._query_on_entry = self._search.query
            if self._search.query.parsed.expression is not None or self._search.sort:
                await self._run_search(self._search.query, self._search.sort)
            if expanded:
                await self._open_search_editor(event)
        self._browser.session.back()

    async def _open_holder(self, build_id: int, event: ui.ActionEvent[AppRequest]) -> None:
        if not await self._select(build_id):
            await event.notice(tr(t"build-id-not-visible = No visible build has that ID."))

    def _find_nodes(self) -> list[AppNode]:
        nodes: list[AppNode] = []
        listed = [saved for saved in self._saved_filters.values() if saved.filter.listing == self._search_scope]
        if listed and self._selected is None:
            applied = self._applied
            nodes.append(
                ui.choices(
                    *(ui.choice(saved.name, key=str(saved.id)) for saved in listed),
                    key="saved-filters",
                    selection=() if applied is None else (str(applied.saved.id),),
                    placeholder=tr(t"catalogue-saved-filters = Saved filters"),
                    on_change=self._choose_saved_filter,
                )
            )
        if self._applied is not None:
            # The saved filter replaces the search, so its controls would change nothing here.
            nodes.append(
                ui.cluster(
                    ui.paragraph(self._applied.saved.name),
                    ui.action_row(
                        ui.action(
                            tr(t"catalogue-saved-filter-clear = Clear filter"),
                            self._clear_saved_filter,
                            key="clear-saved-filter",
                        )
                    ),
                ).unbreakable()
            )
            return nodes
        query = _query_summary(self._search.query, records=self._mode == "records", creators=self._search.creators)
        sort = self._search_fields.sort_label(self._search.sort)
        nodes.append(
            ui.cluster(
                ui.paragraph(
                    query
                    if self._mode == "records" and (not self._search.sort)
                    else tr(t"browse-query-summary = {query} · {sort}")
                ),
                ui.action_row(
                    ui.action(
                        tr(t"build-browser-close-search = Done")
                        if self._guided is not None
                        else tr(t"build-browser-edit-search = Edit search"),
                        self._guided_search,
                        key="guided-search",
                        tone=ui.Tone.SUCCESS if self._guided is not None else ui.Tone.NEUTRAL,
                    )
                ),
            ).unbreakable()
        )
        if self._guided is not None:
            nodes.append(self._guided)
        if self._mode == "records":
            titles = self._search.query.record_titles
            nodes.extend(
                (
                    ui.actions(
                        *(
                            # Buttons rather than toggles: a toggle labels itself "Smallest: Off".
                            ui.action(
                                label,
                                partial(self._toggle_record_category, category),
                                key=category,
                                tone=ui.Tone.SUCCESS if titles and category in titles else ui.Tone.NEUTRAL,
                                available=titles is not None,
                            )
                            for category, label in (
                                (criterion, RECORD_CRITERIA[criterion])
                                for criterion in (
                                    RecordCriterion.SMALLEST,
                                    RecordCriterion.FASTEST,
                                    RecordCriterion.FIRST,
                                )
                            )
                        ),
                        ui.action(
                            tr(t"record-browser-all = All criteria"),
                            partial(self._toggle_record_category, None),
                            key="all-criteria",
                            tone=ui.Tone.SUCCESS if titles == frozenset() else ui.Tone.NEUTRAL,
                            available=titles is not None,
                        ),
                        key="record-categories",
                        overflow=ui.semantic.ControlOverflow.WRAP,
                    ),
                )
            )
            versions = self._search.query.record_versions
            nodes.append(
                ui.actions(
                    *(
                        ui.action(
                            label,
                            partial(self._select_record_version, version),
                            key=version.value,
                            tone=ui.Tone.SUCCESS if versions and version in versions else ui.Tone.NEUTRAL,
                            available=versions is not None,
                        )
                        for version, label in VERSION_SCOPES.items()
                    ),
                    key="record-versions",
                    overflow=ui.semantic.ControlOverflow.WRAP,
                )
            )
        return nodes

    async def _choose_saved_filter(self, event: ChoiceEvent[RedstoneSquid]) -> None:
        await self._apply_saved_filter(self._saved_filters[event.selected[0]])

    async def _apply_saved_filter(self, saved: SavedFilterDetail) -> None:
        self._selected = None
        self._guided = None
        self._show_search_help = False
        applied = _AppliedFilter(saved, self._saved_browser(saved))
        operation = applied.browser.session.operation
        if operation is not None:
            await operation.resolve()
        self._applied = applied

    async def _clear_saved_filter(self, event: ui.ActionEvent[AppRequest]) -> None:
        self._applied = None
        self._selected = None

    def _saved_browser(
        self, saved: SavedFilterDetail
    ) -> (
        widgets.Browser[CatalogueBuildRow, ComponentsV2Target, AppRequest]
        | widgets.Browser[PublicRecordSummary, ComponentsV2Target, AppRequest]
    ):
        """List what the website lists for this filter, so only approved builds."""
        empty = tr(t"catalogue-saved-filter-empty = Nothing matches this filter.")
        chosen = saved.filter
        if isinstance(chosen, BuildsFilter):
            source = _BuildSource(
                self._client,
                frozenset({BuildStatus.APPROVED}),
                self._actor,
                filters=chosen.criteria(),
                sort=chosen.sort,
            )
            newest = chosen.sort in {BuildListSort.NEWEST, BuildListSort.UPDATED}
            return self._build_browser(
                source,
                key="saved-builds",
                empty=empty,
                chronology=ui.sources.Chronology.NEWEST_FIRST if newest else None,
            )
        return record_browser(
            self._client,
            self._open_holder,
            filters=chosen.criteria(),
            sort=chosen.sort,
            key="saved-records",
            empty=empty,
        )

    def _search_actions(self) -> tuple[ui.semantic.Action[AppRequest], ...]:
        return (
            ui.action(
                tr(t"catalogue-search-help = Search help"),
                self._toggle_search_help,
                key="search-help",
                tone=ui.Tone.SUCCESS if self._show_search_help else ui.Tone.NEUTRAL,
            ),
            ui.action(
                tr(t"guided-search-reset = Reset"),
                self._reset_search,
                key="reset",
                available=bool(self._search.query.text or self._search.sort),
            ),
        )

    async def _toggle_search_help(self, _event: ui.ActionEventView) -> None:
        self._show_search_help = not self._show_search_help

    async def _apply_search(self, query: CatalogueQuery, sort: str) -> None:
        await self._run_search(query, sort)
        await self._save_preferences()

    async def _apply_search_example(self, query: str, _event: ui.PressEvent[AppRequest]) -> None:
        await self._apply_search(CatalogueQuery.from_text(self._search_parser, query, typed=False), "")
        if self._guided is not None:
            self._guided.close_panels()

    def _detail(self, build: Build | CatalogueBuildRow | int) -> _BuildDetail:
        """Show a whole build; given an ID or a list entry, the detail loads it."""
        build_id = build if isinstance(build, int) else build.id
        return _BuildDetail(
            build if isinstance(build, Build) else build_id,
            personal=self._personal,
            statuses=self._statuses,
            changes=self._topics.topic("build", str(build_id)),
            client=self._client,
            actor=self._actor,
            render_build=self._render_build,
            grants=self.grants,
            actor_account_id=self._actor_account_id,
            refresh_posts=self._refresh_posts,
        )

    async def _select(self, build_id: int) -> bool:
        build = await self._client.current_application().build_queries.get(build_id)
        if build is None or build.submission_status not in self._statuses:
            return False
        await self._show_build(build)
        return True

    async def _show_build(self, build: Build) -> None:
        source = _NeighbourBuildSource(self._client, self._statuses)
        session = widgets.BrowseSession(
            source, identity=lambda item: str(item.id), pagination=ui.pages.auto(size=1), initial=source.initial(build)
        )
        session.open(str(build.id))
        browser = widgets.Browser(
            session,
            key="linked-build",
            label=_build_label,
            detail=self._detail,
            chronology=ui.sources.Chronology.NEWEST_FIRST,
            layout=self._linked_layout,
        )
        # Prepare the detail before a modal switches views. The parent keeps its own
        # collection and focus while this explicitly opened child browses by build ID.
        await browser.detail_content.resolve()
        detail = cast(_BuildDetail, browser.detail_content.value)
        await detail.projection.resolve()
        self._selected = browser

    async def _open_id(self, event: ui.SubmitEvent[AppRequest]) -> None:
        form = _OpenBuildForm.from_submission(event)
        build_id = form.id
        if not await self._select(build_id):
            await event.notice(tr(t"build-id-not-visible = No visible build has that ID."))
        elif self._mode == "tools":
            selected = self._selected
            self._views.focus("builds")
            await self._switched("tools", event)
            self._selected = selected

    async def _guided_search(self, event: ui.PressEvent[AppRequest]) -> None:
        if self._guided is not None:
            self._guided = None
            return
        await self._open_search_editor(event)

    async def _open_search_editor(self, event: ui.ActionEvent[AppRequest]) -> None:
        self._search_fields = await self._client.current_application().search.fields()
        guided = GuidedSearch(
            self._search,
            parser=self._search_parser,
            on_apply=self._apply_search,
            actions=self._search_actions,
        )
        await guided.start(event)
        self._guided = guided

    @property
    def _search(self) -> CatalogueSearch:
        return self._searches[self._search_scope]

    @property
    def _search_scope(self) -> SearchScope:
        return SearchScope.RECORDS if self._mode == "records" else SearchScope.BUILDS

    @property
    def _search_parser(self) -> SearchQueryParser:
        return SearchQueryParser(self._search_fields, scope=self._search_scope)

    async def _toggle_record_category(
        self, category: RecordCriterion | None, _event: ui.PressEvent[AppRequest]
    ) -> None:
        await self._apply_record_filter(self._search.query.toggle_record_title(self._search_parser, category))

    async def _select_record_version(self, version: RecordVersionShortcut, _event: ui.PressEvent[AppRequest]) -> None:
        await self._apply_record_filter(self._search.query.select_record_version(self._search_parser, version))

    async def _apply_record_filter(self, query: CatalogueQuery | None) -> None:
        if query is None:
            return
        if query.parsed.expression is not None or self._search.sort:
            if query != self._search.query:
                await self._run_search(query, self._search.sort)
        else:
            self._search.apply(query, "")
            self._results = None
            self._selected = None
        await self._save_preferences()

    async def _reset_search(self, _event: ui.ActionEventView) -> None:
        self._search.apply(CatalogueQuery.from_text(self._search_parser, "", typed=False), "")
        self._results = None
        self._selected = None
        if self._guided is not None:
            self._guided.close_panels()
        await self._save_preferences()

    async def _run_search(self, query: CatalogueQuery, sort: str, *, registry: FieldRegistry | None = None) -> None:
        expression = query.parsed.expression
        focus = (
            self._search_focus()
            if sort != self._search.sort and expression == self._search.query.parsed.expression
            else None
        )
        if (
            self._mode == "records"
            and not sort
            and query.source is None
            and isinstance(expression, FieldExpression)
            and isinstance(expression.value, RecordVersionShortcut)
        ):
            self._results = None
            self._accept_search(query, sort)
            return
        request = SearchRequest(
            query.text,
            scope=self._search_scope,
            mode=self._search.mode,
            sort=SearchSort.parse(sort or None),
            page_size=CATALOGUE_PAGE_SIZE,
            visible_statuses=frozenset(status.name.lower() for status in self._statuses),
            group_by_build=self._search_scope is SearchScope.BUILDS,
            include_record_index_health=self._search_scope is SearchScope.RECORDS,
            related_record_limit=2 if self._search_scope is SearchScope.BUILDS else None,
            parsed_query=query.effective_query(self._search_parser),
            anchor=focus,
        )
        async with task_group() as tasks:
            names = tasks.start_soon(self._load_creator_names, expression)
            page = await self._client.current_application().search.search(request, registry=registry)
        results = SearchScreen(
            self._client,
            request,
            page,
            load_build=lambda build_id: self._client.current_application().build_queries.get(build_id),
            render_build=self._render_build,
            build_detail=self._detail,
            open_holder=self._open_holder,
        )
        restored = focus is not None and results.restore_focus(focus)
        self._results = results
        # A holder opened from a record still has that record to return to.
        keep_selected = focus is not None and (focus.resource_kind == "record" or not restored)
        self._accept_search(query, sort, names.return_value, keep_selected=keep_selected)

    async def _load_creator_names(self, expression: QueryExpression | None) -> dict[str, str]:
        """Name each creator a query filters by ID, so its summary does not show the ID."""
        if expression is None:
            return {}
        names: dict[str, str] = {}
        for _, leaf in query_leaves(expression):
            clause = leaf.operand if isinstance(leaf, NotExpression) else leaf
            if not isinstance(clause, FieldExpression):
                continue
            storage, value = clause.stored()
            if storage != ACCOUNT_ID_STORAGE or str(value) in names:
                continue
            profile = await self._client.current_application().accounts.get_public_profile(UUID(str(value)))
            if profile is not None and profile.name is not None:
                names[str(value)] = profile.name
        return names

    def _search_focus(self) -> SearchResultAnchor | None:
        if self._mode == "records":
            if self._results is not None:
                focus = self._results.focus
                if focus is not None:
                    return focus
            elif (browser := self._record_browser) is not None and (record := browser.opened) is not None:
                version_id = record.release.version_id if record.release else None
                return SearchResultAnchor("record", str(RecordDocumentKey(record.record_id, version_id)))
        if self._selected is not None:
            build = self._selected.opened
        elif self._results is not None:
            return self._results.focus
        else:
            build = self._browser.opened if self._mode == "builds" else None
        return SearchResultAnchor("build", str(build.id)) if build is not None else None

    def _accept_search(
        self,
        query: CatalogueQuery,
        sort: str,
        creators: Mapping[str, str] | None = None,
        *,
        keep_selected: bool = False,
    ) -> None:
        self._search.apply(query, sort, creators)
        if not keep_selected:
            self._selected = None
        # A new search shows its results, so help gives way to them.
        self._show_search_help = False

    def _linked_layout(
        self, view: widgets.BrowserView[Build, ComponentsV2Target, AppRequest]
    ) -> ui.DocumentLike[ComponentsV2Target, AppRequest]:
        """Back returns to the originating list or record, bypassing the single-build overview."""
        if view.opened is None:
            return view.render()
        controls = view.controls
        return ui.stack(
            *view.detail(),
            ui.action_row(
                *view.steps(),
                ui.action(
                    controls.chrome.back,
                    partial(self._back, controls),
                    key=f"{controls.key}.back",
                    mode=ui.NAVIGATION_MODE,
                ),
                key=f"{controls.key}.detail-navigation",
            ),
            *view.feedback(),
        )

    async def _back(self, controls: widgets.BrowseControls[Build], _event: ui.ActionEventView) -> None:
        if self._selected is None or self._selected.session is not controls.session or not controls.current:
            return
        self._selected = None
        session = self._browser.session
        if self._mode == "builds" and self._results is None and session.snapshot is not None and session.focus is None:
            session.refresh()


class BuildCreatorsScreen(Screen[None, Any, RedstoneSquid]):
    """The creators of one approved build, opened from its published post."""

    policy = ResponseSpec(audience="personal", timeout=300)

    def __init__(self, build: Build, owners: Mapping[int, UUID]) -> None:
        self.build = build
        self.owners = owners

    @router.route("/builds/{build_id}/creators")
    @classmethod
    async def open(cls, request: AppRequest, build_id: int) -> Self:
        """Open the creators of an approved build that credits anyone."""
        build = await request.client.current_application().build_queries.get(build_id)
        if build is None or build.submission_status is not BuildStatus.APPROVED or not build.credits:
            raise ScreenUnavailable(tr(t"navigation-build-unavailable = That build is unavailable."))
        return cls(build, await request.client.current_application().accounts.credit_owners(build_id))

    @override
    def render(self) -> tuple[AppNode, ...]:
        title = build_reference(self.build).resolve()
        return (
            ui.heading(tr(t"build-creators-heading = Creators of {title}")),
            credit_choices(self.build.credits, self.owners),
        )


def credit_choices(credits: Sequence[Credit], owners: Mapping[int, UUID]) -> AppNode:
    """Open each credit's creator page, or the builds credited to a name nobody has claimed.

    `owners` maps credit positions to the public creator IDs they belong to.
    """
    return ui.choices(
        *(
            ui.choice(
                truncate_display_text(
                    credit.name
                    if credit.role is CreditRole.CREATOR
                    else f"{credit.name} ({CREDIT_ROLES[credit.role].resolve()})",
                    95,
                ),
                key=str(position),
                description=tr(t"build-credit-open-page = Open creator page")
                if position in owners
                else tr(t"build-credit-portfolio = Explore this credited name")
                if credit.name_id is not None
                else tr(t"build-credit-search-name = Builds credited to this name"),
            )
            for position, credit in enumerate(credits)
        ),
        key="creators",
        placeholder=tr(t"build-credit-choice = Explore creators"),
        on_change=partial(_open_credit, credits, owners),
    ).windowed()


async def _open_credit(
    credits: Sequence[Credit], owners: Mapping[int, UUID], event: ChoiceEvent[RedstoneSquid]
) -> None:
    position = int(event.selected[0])
    request = event.context
    if (public_id := owners.get(position)) is not None:
        # Dispatched by address: the creator page module imports this one.
        await request.client.ui_router.dispatch(request, f"/creators/{public_id}")
        return
    if (alias_id := credits[position].name_id) is not None:
        await request.client.ui_router.dispatch(request, f"/credits/{alias_id}")
        return
    query = f"creator:{render_value(credits[position].name, quoted=True)}"
    await request.respond(await BuildBrowseScreen.create_search(request, query=query, typed=False))


def _query_summary(query: CatalogueQuery, *, records: bool, creators: Mapping[str, str]) -> ui.TextLike:
    """Describe the active query as its filters, or as everything when it is empty.

    Typed queries keep their spelling. A query with OR keeps its syntax to show the grouping.
    """
    expression = query.parsed.expression
    if expression is None:
        return tr(t"browse-query-all-records = All records") if records else tr(t"browse-query-all-builds = All builds")
    if query.source is not None or _has_or(expression):
        return inline_code(query.text)
    return Text.join(" · ", [filter_label(leaf, creators) for _, leaf in query_leaves(expression)])


def _has_or(expression: QueryExpression) -> bool:
    match expression:
        case BooleanExpression(operator=BooleanOperator.OR):
            return True
        case BooleanExpression(operands=operands):
            return any(_has_or(item) for item in operands)
        case NotExpression(operand=operand):
            return _has_or(operand)
        case _:
            return False


def _build_label(build: Build | CatalogueBuildRow) -> str:
    """A plain-text label for selection menus, which cannot show the title's Markdown."""
    name = build_reference(build).resolve()
    return truncate_display_text(f"#{build.id} {name}", 100)


def _build_summary(build: CatalogueBuildRow) -> ui.TextLike:
    """A compact list entry; the full card is reserved for an opened build."""
    size = build.dimensions
    return build_row(
        build.id,
        build_label(build),
        subtitle=build_subtitle(build),
        dimensions=(size.width, size.height, size.depth),
        holds_record=build.holds_record,
    )


class _OpenBuildForm(ui.forms.Form[AppRequest]):
    title = tr(t"bot-submission-build-browse-open-build = Open build")

    id = ui.forms.IntField(label=tr(t"bot-submission-build-browse-build-id = Build ID"), minimum=1)
