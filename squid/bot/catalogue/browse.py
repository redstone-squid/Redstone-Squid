"""Canonical build catalogue, review, and schematic workspace."""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import partial
from typing import Any, Literal, Self, cast, override
from urllib.parse import urlencode
from uuid import UUID

import squid_ui as sl
import squid_ui.ext.discord as sd
import squid_ui_widgets as sp
from squid.bot.accounts.identity import with_account
from squid.bot.app import RedstoneSquid
from squid.bot.catalogue import CATALOGUE_PAGE_SIZE, MAX_CATALOGUE_PAGE_SIZE
from squid.bot.catalogue.build_feedback import BuildReportScreen, BuildVersionsScreen
from squid.bot.catalogue.build_label import build_label, build_subtitle
from squid.bot.catalogue.build_records import BuildRecordsScreen
from squid.bot.catalogue.discovery import similar_builds
from squid.bot.catalogue.library import LibraryScreen
from squid.bot.catalogue.record_browser import record_browser
from squid.bot.catalogue.records import RecordsScreen
from squid.bot.catalogue.rows import build_row
from squid.bot.catalogue.schematics.tools import SchematicTools
from squid.bot.catalogue.search.clauses import CatalogueQuery
from squid.bot.catalogue.search.filters import GuidedSearch, SearchSelection
from squid.bot.catalogue.search.help import baseline_search_hint, search_help
from squid.bot.catalogue.search.labels import filter_label
from squid.bot.catalogue.search.results import SearchFocus, SearchScreen
from squid.bot.edit_controller import BoundEdit, EditController
from squid.bot.follows import follow_control
from squid.bot.routes import AppNode, AppRequest, AppRoutes, ScreenUnavailable
from squid.bot.submission.build_card import BuildCard, CardRenderer
from squid.bot.submission.form import start_variation
from squid.bot.submission.ui import controls as build_controls
from squid.bot.submission.ui.impact import review_impact
from squid.bot.submission.ui.lineage import LineageScreen
from squid.bot.ui import tr, truncate_display_text
from squid.bot.utils.permissions import Grants
from squid.core.accounts.models import CataloguePreference
from squid.core.actors import Actor
from squid.core.builds.application import BuildListSort
from squid.core.builds.application.edits import BUILD_STATUS_EDIT, build_target
from squid.core.builds.application.queries import CatalogueBuildRow
from squid.core.builds.domain import BuildStatus, Credit, CreditRole, EditAccess
from squid.core.builds.models import Build
from squid.core.catalogue.domain.baseline import display_baseline
from squid.core.concurrency import task_group
from squid.core.edits.domain import EditValues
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
from squid.core.records.application.read_models import PublicRecordSummary
from squid.core.records.domain import RecordCriterion, RecordVersionShortcut
from squid.core.search.application.completion import render_value
from squid.core.search.application.fields import DEFAULT_FIELD_REGISTRY, FieldRegistry
from squid.core.search.application.parser import QuerySyntaxError, SearchQueryParser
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
from squid.core.vocabulary import RECORD_CRITERIA, VERSION_SCOPES
from squid_i18n import Text, inline_code
from squid_reactivity.topics import Topic, TopicBus
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.sources import batch_fingerprint

type RefreshPosts = Callable[[int], Awaitable[None]]

router = AppRoutes()


class _BuildSource(sl.sources.OffsetSource[CatalogueBuildRow]):
    def __init__(
        self, client: RedstoneSquid, statuses: frozenset[BuildStatus], actor: Callable[[], Awaitable[Actor]]
    ) -> None:
        self._actor = actor
        self._client = client
        self._statuses = statuses

    @override
    async def read(self, offset: int, limit: int) -> sl.sources.Slice[CatalogueBuildRow]:
        application = (
            self._client.application_for(await self._actor())
            if BuildStatus.PENDING in self._statuses
            else self._client.current_application()
        )
        page = await application.build_queries.list_catalogue_rows(
            statuses=self._statuses,
            selector=PageSelector(offset=offset),
            page_size=limit,
        )
        return sl.sources.Slice(page.items, page.total)


class _NeighbourBuildSource:
    """An ID-addressed build context for direct links and related-build screens."""

    capabilities = sl.sources.SourceCapabilities(backward=True)

    def __init__(self, client: RedstoneSquid, statuses: frozenset[BuildStatus]) -> None:
        self._client = client
        self.statuses = statuses

    def initial(self, build: Build) -> sl.sources.LoadedBatch[Build]:
        key = str(build.id)
        batch = sl.sources.Batch(
            sl.sources.Position(key),
            (build,),
            previous=sl.sources.Position(key, direction=sl.sources.Direction.BACKWARD),
            next=sl.sources.Position(key, direction=sl.sources.Direction.FORWARD),
        )
        return sl.sources.LoadedBatch(batch, batch_fingerprint(batch.items, lambda item: str(item.id)))

    async def fetch(self, position: sl.sources.Position, fetch_size: int) -> sl.sources.Batch[Build]:
        assert position.anchor is not None
        build_id = int(position.anchor)
        queries = self._client.current_application().build_queries
        if position.direction is sl.sources.Direction.AROUND:
            build = await queries.get(build_id)
            if build is None or build.submission_status not in self.statuses:
                return sl.sources.Batch(sl.sources.Position(), ())
            return self.initial(build).batch
        # Under the ID sort a build's ID is its sort key, so positions can stay plain build IDs.
        backward = position.direction is sl.sources.Direction.BACKWARD
        page = await queries.list_page(
            statuses=self.statuses,
            sort=BuildListSort.ID,
            selector=PageSelector(cursor=PageCursor(BuildListSort.ID, build_id, build_id, backward=backward)),
            page_size=fetch_size,
        )
        prev = page.prev.cursor if page.prev is not None else None
        next_ = page.next.cursor if page.next is not None else None
        return sl.sources.Batch(
            sl.sources.Position(str(page.items[0].id) if page.items else None),
            page.items,
            previous=None
            if prev is None
            else sl.sources.Position(str(prev.id), direction=sl.sources.Direction.BACKWARD),
            next=None if next_ is None else sl.sources.Position(str(next_.id), direction=sl.sources.Direction.FORWARD),
        )


class _PrivateSchematics(sd.Screen[None, Any, RedstoneSquid]):
    """Keep downloads and previews off the shared build card."""

    policy = sd.ResponseSpec(audience="personal", timeout=300)

    def __init__(self, build_id: int, request: AppRequest, grants: Grants) -> None:
        self.tools = SchematicTools(build_id, client=request.client, grants=grants)

    @override
    def render(self) -> sl.DocumentLike[ComponentsV2Target, AppRequest]:
        return (self.tools,)


class _BuildDetail(sl.Component[ComponentsV2Target, AppRequest]):
    """Show one build and refresh its card when the build topic changes.

    Given only an ID, the build loads on first render; a `Build` is shown immediately.

    Grants choose which review actions appear, and those actions recheck their node.
    """

    _decision: sp.ComponentDriver[sp.DecisionState, ComponentsV2Target, AppRequest] | None = sl.state(None, opaque=True)
    _review: BoundEdit | None = sl.state(None, opaque=True)
    _pending_review: Literal["approve", "reject"] | None = sl.state(None)
    _show_schematics: bool = sl.state(False)
    _more_actions: bool = sl.state(False)

    def __init__(
        self,
        build: Build | int,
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
        if isinstance(build, int):
            build_id, seed = build, None
        else:
            assert build.id is not None
            build_id, seed = build.id, build
        self._changes = changes
        self._personal = personal
        self._statuses = statuses
        self._build_id = build_id
        self._seed: Build | None = seed
        self.controller = EditController(client, actor, self._refresh_review)
        self._client = client
        self.schematics = SchematicTools(
            build_id,
            client=client,
            grants=grants,
            show_details=lambda: self._show_schematics,
        )
        self._render_build = render_build
        self.grants = grants
        self._actor_account_id = actor_account_id
        self._refresh_posts = refresh_posts

    @sl.resource(pending=sl.resources.PendingMode.ATOMIC)
    async def projection(
        self,
    ) -> tuple[Build, AppNode, bool, Mapping[int, UUID]] | None:
        self._changes.watch()
        build, self._seed = self._seed, None
        application = self._client.current_application()
        if build is None:
            build = await application.build_queries.get(self._build_id)
        if build is None or build.submission_status not in self._statuses:
            return None
        async with task_group() as tasks:
            schematic = (
                tasks.start_soon(application.schematics.featured_for_build, self._build_id)
                if application.schematics.available
                else None
            )
            owners = await application.accounts.credit_owners(self._build_id) if build.credits else {}
        has_schematic = schematic is not None and schematic.return_value is not None
        return build, self._render_build(build), has_schematic, owners

    @sl.resource(pending=sl.resources.PendingMode.ATOMIC)
    async def has_lineage(self) -> bool:
        """Only the expanded actions need to know about successors."""
        projection = await self.projection
        if projection is None:
            return False
        build = projection[0]
        if build.predecessor_id is not None:
            return True
        successors, _ = await self._client.current_application().build_queries.iterations(build)
        return bool(successors)

    @override
    def render(self) -> sl.DocumentLike[ComponentsV2Target, AppRequest]:
        projection = self.projection.latest_ready
        if projection is None:
            return (sl.note(tr(t"search-build-load-failed = Could not load this build.")),)
        if projection.value is None:
            return (sl.note(tr(t"build-search-build-unavailable = That build is no longer available.")),)
        build, node, has_schematic, owners = projection.value
        if self._decision is not None:
            return (node, self._decision)
        nodes: list[AppNode] = [node]
        if build.credits:
            nodes.append(credit_choices(build.credits, owners))
        if actions := self._detail_actions(build, has_schematic=has_schematic):
            nodes.append(actions)
        nodes.extend(self.controller.controls())
        if has_schematic and self._personal:
            nodes.append(self.schematics)
        return nodes

    async def _toggle_actions(self, _event: sl.PressEvent[AppRequest]) -> None:
        self._more_actions = not self._more_actions

    async def _toggle_schematics(self, event: sd.PressEvent[RedstoneSquid]) -> None:
        if not self._personal:
            request = event.context
            await request.respond(_PrivateSchematics(self._build_id, request, await Grants.load(request)))
            return
        self._show_schematics = not self._show_schematics

    def _detail_actions(self, build: Build, *, has_schematic: bool) -> AppNode | None:
        actions: list[sl.semantic.Action[AppRequest] | sl.semantic.RoutedAction | sl.semantic.Link] = []
        assert build.id is not None
        if build.submission_status is BuildStatus.APPROVED:
            actions.extend(
                (
                    sl.routed_action(
                        tr(t"build-records-action = Records"),
                        BuildRecordsScreen.open.custom_id(build_id=build.id),
                        key="records",
                    ),
                    sl.routed_action(
                        tr(t"build-save-action = Save"),
                        LibraryScreen.for_build.custom_id(build_id=build.id),
                        key="save",
                    ),
                    sl.routed_action(
                        tr(t"build-similar-action = Similar"),
                        similar_builds.custom_id(build_id=build.id),
                        key="similar",
                    ),
                )
            )
        if has_schematic:
            actions.append(
                sl.action(
                    tr(t"build-schematic-tools-hide = Hide schematic tools")
                    if self._show_schematics
                    else tr(t"build-schematic-tools-show = Schematic tools"),
                    self._toggle_schematics,
                    key="schematic-tools",
                )
            )
        if build.submission_status is BuildStatus.APPROVED:
            actions.append(
                sl.action(
                    tr(t"build-actions-less = Less") if self._more_actions else tr(t"build-actions-more = More"),
                    self._toggle_actions,
                    key="more-actions",
                )
            )
            if not self._more_actions:
                return sl.actions(*actions, key="build-actions", overflow=sl.semantic.ControlOverflow.WRAP)
            if (lineage := self.has_lineage.latest_ready) is not None and lineage.value:
                actions.append(
                    sl.routed_action(
                        tr(t"build-lineage-action = Design lineage"),
                        LineageScreen.open_detail.custom_id(build_id=build.id),
                        key="lineage",
                    )
                )
            if BUILD_SUBMISSION_CREATE in self.grants:
                actions.append(
                    sl.routed_action(
                        tr(t"build-variation-action = Start a variation"),
                        start_variation.custom_id(build_id=build.id),
                        key="variation",
                    )
                )
        if (
            build.edit_access(self._actor_account_id, may_edit_any=BUILD_SUBMISSION_EDIT in self.grants)
            is not EditAccess.NONE
        ):
            actions.append(
                sl.routed_action(
                    tr(t"bot-submission-build-browse-edit = Edit"),
                    build_controls.edit_build.custom_id(build_id=build.id),
                    key="edit",
                )
            )
        if build.submission_status is BuildStatus.APPROVED:
            actions.append(
                sl.routed_action(
                    tr(t"build-post-versions = Versions"),
                    BuildVersionsScreen.open.custom_id(build_id=build.id),
                    key="versions",
                )
            )
            actions.append(
                sl.routed_action(
                    tr(t"build-post-report = Report"),
                    BuildReportScreen.open.custom_id(build_id=build.id),
                    key="report",
                )
            )
        if self._client.notification_site_url and build.submission_status is BuildStatus.APPROVED:
            actions.append(
                sl.link(
                    tr(t"build-browse-view-web = View build on web"),
                    f"{self._client.notification_site_url}/builds/{build.id}",
                    key="view-web",
                )
            )
        if build.submission_status is BuildStatus.PENDING and BUILD_SUBMISSION_APPROVE in self.grants:
            actions.append(
                sl.routed_action(
                    tr(t"record-impact-action = Record impact"),
                    review_impact.custom_id(build_id=build.id),
                    key="impact",
                )
            )
            actions.append(
                sl.action(
                    tr(t"bot-submission-build-browse-approve = Approve"),
                    partial(self._request_approve, build.revision),
                    key="approve",
                    tone=sl.Tone.SUCCESS,
                )
            )
        if build.submission_status is BuildStatus.PENDING and BUILD_SUBMISSION_REJECT in self.grants:
            actions.append(
                sl.action(
                    tr(t"bot-submission-build-browse-reject = Reject"),
                    partial(self._request_reject, build.revision),
                    key="reject",
                    tone=sl.Tone.DANGER,
                )
            )
        if not actions:
            return None
        return sl.actions(*actions, key="build-actions", overflow=sl.semantic.ControlOverflow.WRAP)

    def _review_prompt(self) -> AppNode:
        build_id = self._build_id
        if self._pending_review == "approve":
            return sl.section(
                sl.paragraph(tr(t"build-review-approve-effect = The build becomes visible in the public catalogue.")),
                title=sl.heading(tr(t"build-review-approve-title = Approve build #{build_id!s}?")),
                accent=sl.Tone.SUCCESS,
            )
        return sl.section(
            sl.paragraph(tr(t"build-review-reject-effect = The build is rejected and leaves the catalogue.")),
            title=sl.heading(tr(t"build-review-reject-title = Reject build #{build_id!s}?")),
            accent=sl.Tone.DANGER,
        )

    async def _request_approve(self, revision: int, _event: sl.ActionEventView) -> None:
        self._request_review("approve", revision)

    async def _request_reject(self, revision: int, _event: sl.ActionEventView) -> None:
        self._request_review("reject", revision)

    def _request_review(self, action: Literal["approve", "reject"], revision: int) -> None:
        self._review = self.controller.bind(BUILD_STATUS_EDIT, build_target(self._build_id), revision)
        self._pending_review = action
        confirm = (
            sp.DecisionOption("confirm", tr(t"bot-submission-build-browse-approve = Approve"), sl.Tone.SUCCESS)
            if action == "approve"
            else sp.DecisionOption("confirm", tr(t"bot-submission-build-browse-reject = Reject"), sl.Tone.DANGER)
        )
        self._decision = sp.Decision[ComponentsV2Target, AppRequest](
            self._review_prompt(),
            (
                confirm,
                sp.DecisionOption("cancel", tr(t"bot-submission-build-browse-cancel = Cancel")),
            ),
            key="build-review",
        ).build_component(on_decide=self._decide_review)

    async def _decide_review(self, event: sp.TransitionEvent[sp.DecisionState], choice: str) -> None:
        action = self._pending_review
        review = self._review
        self._pending_review = None
        self._decision = None
        if choice == "cancel" or action is None:
            return
        node = BUILD_SUBMISSION_APPROVE if action == "approve" else BUILD_SUBMISSION_REJECT
        if not await self.grants.confirm(event.source, node):
            return

        async def apply_review(source: sd.ActionEvent, _account_id: int) -> None:
            if not await self.grants.confirm(source, node):
                return
            assert review is not None
            await review.save(
                EditValues.of(
                    {"submission_status": (BuildStatus.APPROVED if action == "approve" else BuildStatus.REJECTED).value}
                ),
                tr(t"build-review-state-updated = Build review state updated."),
            )
            await source.notice(tr(t"build-review-state-updated = Build review state updated."))

        source = cast(sd.ActionEvent, event.source)
        if self._actor_account_id is not None:
            await apply_review(source, self._actor_account_id)
        else:
            await with_account(source, apply_review)

    async def _refresh_review(self) -> None:
        self.projection.invalidate()
        await self._refresh_posts(self._build_id)


@dataclass(frozen=True, slots=True)
class _TabSearch:
    query: CatalogueQuery = CatalogueQuery()
    sort: str = ""
    mode: SearchMode = SearchMode.LEXICAL


class BuildBrowseScreen(sd.Screen[None, Any, RedstoneSquid]):
    """A live build workspace that ends when replaced or timed out."""

    # Expanded filters, a populated build with tools, and search help can each
    # need their own message. Keep all three available while browsing.
    policy = sd.ResponseSpec(
        audience="personal",
        timeout=300,
        live_updates=True,
        session=sd.SessionSpec("build-browse"),
        max_messages=3,
    )

    _results: SearchScreen | None = sl.state(None, opaque=True)
    _show_search_help: bool = sl.state(False)
    _query: CatalogueQuery = sl.state(CatalogueQuery())
    # Reloaded by each search rather than restored, like the results they describe.
    _creator_names: Mapping[str, str] = sl.state(factory=dict, opaque=True)
    _sort: str = sl.state("")
    _search_mode: SearchMode = sl.state(SearchMode.LEXICAL)
    _search_fields: FieldRegistry = sl.state(DEFAULT_FIELD_REGISTRY, opaque=True)
    _build_search: _TabSearch = sl.state(_TabSearch())
    _record_search: _TabSearch = sl.state(_TabSearch(query=CatalogueQuery(RecordQuery(None, ""))))
    _guided: GuidedSearch | None = sl.state(None, opaque=True)
    _mode: Literal["builds", "records", "tools"] = sl.state("builds")
    _selected: sp.Browser[Build, ComponentsV2Target, AppRequest] | None = sl.state(None, opaque=True)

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
    ) -> None:
        # Capture the viewer's baseline while the catalogue is being opened.
        self._baseline_hint = baseline_search_hint()
        self._help_panels: dict[SearchScope, sp.Tabs[ComponentsV2Target, AppRequest]] = {}
        self._client = client
        self._mode = "records" if initial_records else "builds"
        self._query = self._record_search.query if self._mode == "records" else self._build_search.query
        self._records = {
            version: record_browser(client, self._open_holder, version_scope=version)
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
        self._browser = sp.Browser(
            _BuildSource(client, self._statuses, actor),
            key="builds",
            identity=lambda build: str(build.id),
            label=_build_label,
            summary=_build_summary,
            detail=self._detail,
            refresh_on_back=True,
            pagination=sl.pages.numbered(size=CATALOGUE_PAGE_SIZE, adjustable=True, maximum=MAX_CATALOGUE_PAGE_SIZE),
            title=tr(t"bot-submission-build-browse-build-catalogue = Build catalogue"),
            empty=tr(t"build-list-empty = No builds are available."),
            # `_BuildSource` uses the default listing order: highest, so newest, build ID first.
            chronology=sl.sources.Chronology.NEWEST_FIRST,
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
            render_build=partial(BuildCard.for_invocation, request.client),
            grants=grants,
            actor_account_id=subject.account_id,
            refresh_posts=refresh_posts,
            record_tools=record_tools,
            initial_records=initial_records,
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
            tab = _TabSearch(query, preference.sort if field is not None and field.supports_sort else "")
            if scope is SearchScope.RECORDS:
                self._record_search = tab
            else:
                self._build_search = tab
        active = self._record_search if self._mode == "records" else self._build_search
        if active.query.text or active.sort:
            await self._run_search(active.query, active.sort, registry=self._search_fields)

    async def _save_preferences(self) -> None:
        if self._actor_account_id is not None:
            await self._client.application_for(await self._actor()).accounts.save_catalogue_preference(
                scope=self._search_scope,
                filters=self._query.preference_filters(self._search_parser),
                sort=self._sort,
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
        screen._search_mode = mode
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

    @override
    def render(self) -> tuple[AppNode, ...]:
        if self._mode == "tools" and self._record_tools is not None:
            # A build opened from Record tools replaces them until its Back returns there.
            return (self._workspace_controls(), self._selected or self._record_tools)
        nodes = [self._workspace_controls(), *self._find_nodes()]
        if self._show_search_help:
            nodes.append(self._help_panels[self._search_scope])
            nodes.append(
                sl.actions(
                    sl.action(
                        tr(t"catalogue-search-help-close = Close help"), self._toggle_search_help, key="close-help"
                    ),
                    key="help-actions",
                    overflow="menu",
                )
            )
        if self._selected is not None:
            nodes.append(self._selected)
        elif self._results is not None:
            nodes.append(self._results)
        else:
            nodes.append(self._record_browser or self._browser)
        return tuple(nodes)

    def _prepare_search_help(self) -> None:
        if self._show_search_help and self._search_scope not in self._help_panels:
            self._help_panels[self._search_scope] = search_help(
                records=self._mode == "records", hint=self._baseline_hint, apply_example=self._apply_search_example
            )

    @property
    def _record_browser(self) -> sp.Browser[PublicRecordSummary, ComponentsV2Target, AppRequest] | None:
        if self._mode != "records":
            return None
        expression = self._query.parsed.expression
        version = (
            expression.value
            if isinstance(expression, FieldExpression) and isinstance(expression.value, RecordVersionShortcut)
            else RecordVersionShortcut.ALL_TIME
        )
        return self._records[version]

    def _workspace_controls(self) -> AppNode:
        browse_url = None
        if self._client.notification_site_url and self._mode != "tools" and self._selected is None:
            path = "/builds"
            query_text = self._query.text
            if self._mode == "records":
                query_text = self._query.effective_query(self._search_parser).normalized
            if query_text:
                query = urlencode({"scope": self._mode, "q": query_text})
                path = f"/search?{query}"
            browse_url = self._client.notification_site_url + path

        def tab(mode: Literal["builds", "records", "tools"], label: Text, key: str) -> sl.semantic.Action[AppRequest]:
            return sl.action(
                label,
                partial(self._switch, mode),
                key=key,
                emphasis=sl.semantic.Emphasis.STRONG if self._mode == mode else sl.semantic.Emphasis.NORMAL,
                available=self._mode != mode,
            )

        return sl.actions(
            tab("builds", tr(t"build-browse-all-builds = Builds"), "all-builds"),
            tab("records", tr(t"build-browse-records = Records"), "all-records"),
            self._record_tools is not None
            and tab("tools", tr(t"build-browse-record-tools = Record tools"), "record-tools"),
            sl.form_trigger(
                tr(t"bot-submission-build-browse-open-by-id = Open by ID"),
                _OpenBuildForm().spec(),
                key="open-id",
                on_submit=self._open_id,
            ),
            self._mode == "builds"
            and self._selected is None
            and self._search_mode is SearchMode.LEXICAL
            and 0 < len(self._query.text.strip()) <= 400
            and follow_control(
                SubscriptionTarget(SubscriptionKind.BUILD_SEARCH, search_query=self._query.text.strip())
            ),
            browse_url is not None
            and len(browse_url) <= 512
            and sl.link(tr(t"build-browse-web = Browse on web"), browse_url, key="browse-web"),
            key="catalogue-views",
            overflow=sl.semantic.ControlOverflow.WRAP,
        )

    async def _switch(self, mode: Literal["builds", "records", "tools"], event: sl.ActionEventView) -> None:
        if mode == self._mode:
            return
        if self._mode != "tools":
            active = _TabSearch(self._query, self._sort, self._search_mode)
            if self._mode == "builds" and active != self._build_search:
                self._build_search = active
                self._record_search = replace(
                    self._record_search,
                    query=self._record_search.query.with_shared_from(
                        SearchQueryParser(self._search_fields, scope=SearchScope.RECORDS), active.query
                    ),
                )
            elif self._mode == "records" and active != self._record_search:
                self._record_search = active
                self._build_search = replace(
                    self._build_search,
                    query=self._build_search.query.with_shared_from(
                        SearchQueryParser(self._search_fields, scope=SearchScope.BUILDS), active.query
                    ),
                )
        self._results = None
        self._mode = mode
        self._selected = None
        if mode != "tools":
            self._prepare_search_help()
            expanded = self._guided is not None
            self._guided = None
            saved = self._record_search if mode == "records" else self._build_search
            self._query, self._sort, self._search_mode = saved.query, saved.sort, saved.mode
            if saved.query.parsed.expression is not None or saved.sort:
                await self._run_search(saved.query, saved.sort)
            if expanded:
                await self._open_search_editor()
        await self._browser.return_to_overview(event)

    async def _open_holder(self, build_id: int, event: sl.ActionEvent[AppRequest]) -> None:
        if not await self._select(build_id):
            await event.notice(tr(t"build-id-not-visible = No visible build has that ID."))

    def _find_nodes(self) -> list[AppNode]:
        nodes: list[AppNode] = []
        query = _query_summary(self._query, records=self._mode == "records", creators=self._creator_names)
        sort = self._search_fields.sort_label(self._sort)
        nodes.append(
            sl.cluster(
                sl.paragraph(
                    query
                    if self._mode == "records" and (not self._sort)
                    else tr(t"browse-query-summary = {query} · {sort}")
                ),
                sl.action_row(
                    sl.action(
                        tr(t"build-browser-close-search = Done")
                        if self._guided is not None
                        else tr(t"build-browser-edit-search = Edit search"),
                        self._guided_search,
                        key="guided-search",
                        tone=sl.Tone.SUCCESS if self._guided is not None else sl.Tone.NEUTRAL,
                    )
                ),
            ).unbreakable()
        )
        if self._guided is not None:
            nodes.append(self._guided)
        if self._mode == "records":
            titles = self._query.record_titles
            nodes.extend(
                (
                    sl.actions(
                        *(
                            # Buttons rather than toggles: a toggle labels itself "Smallest: Off".
                            sl.action(
                                label,
                                partial(self._toggle_record_category, category),
                                key=category,
                                tone=sl.Tone.SUCCESS if titles and category in titles else sl.Tone.NEUTRAL,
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
                        sl.action(
                            tr(t"record-browser-all = All criteria"),
                            partial(self._toggle_record_category, None),
                            key="all-criteria",
                            tone=sl.Tone.SUCCESS if titles == frozenset() else sl.Tone.NEUTRAL,
                            available=titles is not None,
                        ),
                        key="record-categories",
                        overflow=sl.semantic.ControlOverflow.WRAP,
                    ),
                )
            )
            versions = self._query.record_versions
            nodes.append(
                sl.actions(
                    *(
                        sl.action(
                            label,
                            partial(self._select_record_version, version),
                            key=version.value,
                            tone=sl.Tone.SUCCESS if versions and version in versions else sl.Tone.NEUTRAL,
                            available=versions is not None,
                        )
                        for version, label in VERSION_SCOPES.items()
                    ),
                    key="record-versions",
                    overflow=sl.semantic.ControlOverflow.WRAP,
                )
            )
        return nodes

    def _search_actions(self) -> tuple[sl.semantic.Action[AppRequest], ...]:
        return (
            sl.action(
                tr(t"catalogue-search-help = Search help"),
                self._toggle_search_help,
                key="search-help",
                tone=sl.Tone.SUCCESS if self._show_search_help else sl.Tone.NEUTRAL,
            ),
            sl.action(
                tr(t"guided-search-reset = Reset"),
                self._reset_search,
                key="reset",
                available=bool(self._query.text or self._sort),
            ),
        )

    async def _toggle_search_help(self, _event: sl.ActionEventView) -> None:
        self._show_search_help = not self._show_search_help
        self._prepare_search_help()

    async def _apply_search_example(self, query: str, _event: sl.PressEvent[AppRequest]) -> None:
        await self._run_search(CatalogueQuery.from_text(self._search_parser, query, typed=False), "")
        await self._save_preferences()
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
        session = sp.BrowseSession(
            source, identity=lambda item: str(item.id), pagination=sl.pages.auto(size=1), initial=source.initial(build)
        )
        session.open(str(build.id), revision=session.revision)
        browser = sp.Browser(
            session,
            key="linked-build",
            label=_build_label,
            detail=self._detail,
            chronology=sl.sources.Chronology.NEWEST_FIRST,
            # The browser's own list would hold only the opened build; Back returns to the
            # catalogue, search results, or record that the build was opened from.
            on_back=self._back,
        )
        # Prepare the detail before a modal switches views. The parent keeps its own
        # collection and focus while this explicitly opened child browses by build ID.
        await browser.detail_content.resolve()
        detail = cast(_BuildDetail, browser.detail_content.value)
        await detail.projection.resolve()
        self._selected = browser

    async def _open_id[ContextT](self, event: sl.SubmitEvent[ContextT]) -> None:
        form = _OpenBuildForm.from_submission(event)
        build_id = form.id
        if not await self._select(build_id):
            await event.notice(tr(t"build-id-not-visible = No visible build has that ID."))
        elif self._mode == "tools":
            selected = self._selected
            await self._switch("builds", event)
            self._selected = selected

    async def _guided_search(self, event: sl.PressEvent[AppRequest]) -> None:
        if self._guided is not None:
            self._guided = None
            return
        await self._open_search_editor()

    async def _open_search_editor(self) -> None:
        async def selected(selection: SearchSelection) -> None:
            await self._run_search(selection.query, selection.sort)
            await self._save_preferences()

        self._search_fields = await self._client.current_application().search.fields()
        self._guided = GuidedSearch(
            self._client,
            parser=self._search_parser,
            query=self._query,
            sort=self._sort,
            on_apply=selected,
            actions=self._search_actions,
            creators=self._creator_names,
        )

    @property
    def _search_scope(self) -> SearchScope:
        return SearchScope.RECORDS if self._mode == "records" else SearchScope.BUILDS

    @property
    def _search_parser(self) -> SearchQueryParser:
        return SearchQueryParser(self._search_fields, scope=self._search_scope)

    async def _toggle_record_category(
        self, category: RecordCriterion | None, _event: sl.PressEvent[AppRequest]
    ) -> None:
        await self._apply_record_filter(self._query.toggle_record_title(self._search_parser, category))

    async def _select_record_version(self, version: RecordVersionShortcut, _event: sl.PressEvent[AppRequest]) -> None:
        await self._apply_record_filter(self._query.select_record_version(self._search_parser, version))

    async def _apply_record_filter(self, query: CatalogueQuery | None) -> None:
        if query is None:
            return
        if query.parsed.expression is not None or self._sort:
            if query != self._query:
                await self._run_search(query, self._sort)
        else:
            self._query = query
            self._results = None
            self._selected = None
            if self._guided is not None:
                self._guided.query = query
        await self._save_preferences()

    async def _reset_search(self, _event: sl.ActionEventView) -> None:
        self._query = CatalogueQuery.from_text(self._search_parser, "", typed=False)
        self._sort = ""
        self._results = None
        self._selected = None
        if self._guided is not None:
            self._guided.close_panels()
            self._guided.query = self._query
            self._guided.sort = self._sort
        await self._save_preferences()

    async def _run_search(self, query: CatalogueQuery, sort: str, *, registry: FieldRegistry | None = None) -> None:
        expression = query.parsed.expression
        focus = self._search_focus() if sort != self._sort and expression == self._query.parsed.expression else None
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
            mode=self._search_mode,
            sort=SearchSort.parse(sort or None),
            page_size=CATALOGUE_PAGE_SIZE,
            visible_statuses=frozenset(status.name.lower() for status in self._statuses),
            group_by_build=self._search_scope is SearchScope.BUILDS,
            include_record_index_health=self._search_scope is SearchScope.RECORDS,
            related_record_limit=2 if self._search_scope is SearchScope.BUILDS and focus is None else None,
            parsed_query=query.effective_query(self._search_parser),
            anchor=focus.anchor if focus is not None else None,
        )
        async with task_group() as tasks:
            names = tasks.start_soon(self._load_creator_names, expression)
            page = await self._client.current_application().search.search(request, registry=registry)
        self._creator_names = names.return_value
        results = SearchScreen(
            self._client,
            request,
            page,
            load_build=lambda build_id: self._client.current_application().build_queries.get(build_id),
            render_build=self._render_build,
            build_detail=self._detail,
            open_holder=self._open_holder,
        )
        restored = focus is not None and await results.restore_focus(focus)
        self._results = results
        # A holder opened from a record still has that record to return to.
        keep_selected = focus is not None and (focus.record_id is not None or not restored)
        self._accept_search(query, sort, keep_selected=keep_selected)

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

    def _search_focus(self) -> SearchFocus | None:
        if self._mode == "records":
            if self._results is not None:
                focus = self._results.focus
                if focus is not None:
                    return focus
            elif (browser := self._record_browser) is not None and (record := browser.opened) is not None:
                version_id = record.release.version_id if record.release else None
                record_id = str(RecordDocumentKey(record.record_id, version_id))
                return SearchFocus(SearchResultAnchor("record", record_id), record_id=record_id, show_records=True)
        if self._selected is not None:
            build = self._selected.opened
        elif self._results is not None:
            return self._results.focus
        else:
            build = self._browser.opened if self._mode == "builds" else None
        return SearchFocus(SearchResultAnchor("build", str(build.id))) if build is not None else None

    def _accept_search(self, query: CatalogueQuery, sort: str, *, keep_selected: bool = False) -> None:
        self._query = query
        self._sort = sort
        if self._guided is not None:
            self._guided.query = query
            self._guided.sort = sort
        if not keep_selected:
            self._selected = None
        # A new search shows its results, so help gives way to them.
        self._show_search_help = False

    async def _back(self, _event: sl.ActionEventView) -> None:
        self._selected = None
        session = self._browser.session
        if self._mode == "builds" and self._results is None and session.snapshot is not None and session.focus is None:
            session.move("refresh", revision=session.revision)


class BuildCreatorsScreen(sd.Screen[None, Any, RedstoneSquid]):
    """The creators of one approved build, opened from its published post."""

    policy = sd.ResponseSpec(audience="personal", timeout=300)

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
        title = build_label(self.build).resolve()
        return (
            sl.heading(tr(t"build-creators-heading = Creators of {title}")),
            credit_choices(self.build.credits, self.owners),
        )


def credit_choices(credits: Sequence[Credit], owners: Mapping[int, UUID]) -> AppNode:
    """Open each credit's creator page, or the builds credited to a name nobody has claimed.

    `owners` maps credit positions to the public creator IDs they belong to.
    """
    return sl.choices(
        *(
            sl.choice(
                truncate_display_text(
                    credit.name if credit.role is CreditRole.CREATOR else f"{credit.name} ({credit.role.value})", 95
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
    credits: Sequence[Credit], owners: Mapping[int, UUID], event: sd.ChoiceEvent[RedstoneSquid]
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


def _query_summary(query: CatalogueQuery, *, records: bool, creators: Mapping[str, str]) -> sl.TextLike:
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
    name = build_label(build).resolve()
    return truncate_display_text(f"#{build.id} {name}", 100)


def _build_summary(build: CatalogueBuildRow) -> sl.TextLike:
    """A compact list entry; the full card is reserved for an opened build."""
    size = build.dimensions
    row = build_row(build.id, build_label(build), (size.width, size.height, size.depth))
    subtitle = build_subtitle(build)
    return Text.join("\n", (row, subtitle)) if subtitle else row


class _OpenBuildForm(sl.forms.Form[AppRequest]):
    title = tr(t"bot-submission-build-browse-open-build = Open build")

    id = sl.forms.IntField(label=tr(t"bot-submission-build-browse-build-id = Build ID"), minimum=1)
