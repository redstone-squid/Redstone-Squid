"""Mounted squid-ui component for interactive search results."""

from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import partial
from typing import Any, Protocol, override

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.app import RedstoneSquid
from squid.bot.catalogue import MAX_CATALOGUE_PAGE_SIZE
from squid.bot.catalogue.build_label import build_count, build_label, build_reference, build_subtitle
from squid.bot.catalogue.build_records import history_action, measurements_text
from squid.bot.catalogue.record_display import BuildOpener, RecordResults, record_result_line
from squid.bot.catalogue.rows import RECORD_MARKER, build_row, catalogue_row
from squid.bot.catalogue.search.clauses import CatalogueQuery
from squid.bot.catalogue.search.help import baseline_search_hint
from squid.bot.catalogue.span_display import span_lines
from squid.bot.routes import AppNode, AppRequest
from squid.bot.submission.build_card import CardRenderer
from squid.bot.ui import tr, truncate_display_text
from squid.core.builds.domain import BuildStatus
from squid.core.builds.models import Build
from squid.core.pagination import MAX_PAGE_OFFSET
from squid.core.records.domain.models import RecordCriterion, RecordVersionShortcut
from squid.core.search.application.fields import DEFAULT_FIELD_REGISTRY
from squid.core.search.application.query_analysis import required_keywords
from squid.core.search.application.results import (
    BuildSearchHit,
    MetadataSearchHit,
    RecordSearchHit,
    SearchHit,
    SearchPage,
    SpanSearchHit,
)
from squid.core.search.domain import (
    FieldMatch,
    SearchEvidence,
    SearchRequest,
    SearchResultAnchor,
    SearchScope,
    SearchText,
)
from squid.core.search.domain.query import RecordQuery
from squid.core.search.domain.text import normalize_text
from squid.core.vocabulary import RECORD_CRITERIA, VERSION_SCOPES, VOCABULARY
from squid_i18n import Text, md_tr, underline
from squid_reactivity import untracked
from squid_ui.ext.discord import ResponseSpec, Screen, SessionSpec
from squid_ui.ext.discord.target_types import ComponentsV2Target


class BuildLoader(Protocol):
    async def __call__(self, build_id: int) -> Build | None: ...


type BuildDetailFactory = Callable[[int], AppNode]
"""Build the full, interactive view of one build, given its ID, for a host that has one."""


def _hit_identity(hit: SearchHit) -> str:
    return f"{hit.resource_kind}:{hit.source_id}"


@dataclass(frozen=True, slots=True, kw_only=True)
class _SearchBatch(ui.sources.Batch[SearchHit]):
    """Publish the request, warnings and counts together with the rows they describe."""

    request: SearchRequest
    page: SearchPage

    @classmethod
    def from_page(cls, request: SearchRequest, page: SearchPage) -> _SearchBatch:
        if page.offset is not None and page.offset != request.offset:
            request = replace(request, offset=page.offset)
        # Page numbers cover only reachable groups. The heading still uses the full result count,
        # and a total that is only a lower bound numbers no pages at all.
        reachable = (MAX_PAGE_OFFSET // request.page_size + 1) * request.page_size
        return cls(
            ui.sources.Position(_hit_identity(page.hits[0]) if page.hits else None, request.offset),
            page.hits,
            previous=ui.sources.Position(offset=page.prev.offset)
            if page.prev is not None and page.prev.offset is not None
            else None,
            next=ui.sources.Position(offset=page.next.offset)
            if page.next is not None and page.next.offset is not None
            else None,
            item_count=None if page.total_is_bounded else min(page.total, reachable),
            request=request,
            page=page,
        )


class _SearchSource:
    capabilities = ui.sources.SourceCapabilities(
        backward=True,
        offsets=True,
        fixed_groups=True,
        jumpable=True,
        count=ui.sources.CountPrecision.EXACT,
        optional_count=True,
    )

    def __init__(self, client: RedstoneSquid, request: SearchRequest) -> None:
        self._client = client
        # An anchor locates the first page after restoring focus. Reusing it
        # would override the offset on every subsequent page turn.
        self.base_request = replace(request, anchor=None)

    async def fetch(self, position: ui.sources.Position, fetch_size: int) -> _SearchBatch:
        offset = min(position.offset, MAX_PAGE_OFFSET) // fetch_size * fetch_size
        request = replace(self.base_request, offset=offset, page_size=fetch_size)
        search = self._client.current_application().search
        page = await search.search(request)
        if offset and offset >= page.total:
            request = replace(request, offset=max(0, (page.total - 1) // fetch_size * fetch_size))
            page = await search.search(request)
        return _SearchBatch.from_page(request, page)


class _SearchDetail(ui.Component[ComponentsV2Target, AppRequest]):
    _build_node: AppNode | None = ui.state(None, opaque=True)

    def __init__(
        self,
        hit: SearchHit,
        *,
        load_build: BuildLoader | None,
        render_build: CardRenderer | None,
        build_detail: BuildDetailFactory | None = None,
        site_url: str | None = None,
    ) -> None:
        self.hit = hit
        self._site_url = site_url
        self._load_build = load_build
        self._render_build = render_build
        build_id = _build_id(hit)
        self._full_build = build_detail(build_id) if build_detail is not None and build_id is not None else None

    @override
    def render(self) -> ui.DocumentLike[ComponentsV2Target, AppRequest]:
        if self._full_build is not None:
            # The host's build view replaces the preview, so the result opens in one step.
            if isinstance(self.hit, RecordSearchHit):
                return (_record_heading(self.hit), self._full_build)
            return self._full_build
        detail = self._build_node or ui.section(
            ui.paragraph(_detail_text(self.hit)).truncate(),
            title=ui.heading(_hit_label(self.hit)),
            accent=ui.Tone.SUCCESS,
        )
        build_id = _build_id(self.hit)
        return (
            detail,
            isinstance(self.hit, SpanSearchHit)
            and self._site_url is not None
            and ui.actions(
                ui.link(
                    tr(t"record-span-open = Open on the website"),
                    f"{self._site_url}/records/{self.hit.edition.lower()}/spans/{self.hit.record_id}",
                    key="open-span",
                ),
                key="span-actions",
                overflow="menu",
            ),
            build_id is not None
            and ui.actions(
                ui.action(
                    tr(t"bot-submission-search-view-view-build = Expand"),
                    self._open_build,
                    key="open-build",
                    mode=ui.NAVIGATION_MODE,
                ),
                key="build-actions",
                overflow="menu",
            ),
        )

    async def _open_build(self, event: ui.ActionEvent[AppRequest]) -> None:
        build_id = _build_id(self.hit)
        if build_id is None or self._load_build is None or self._render_build is None:
            await event.notice(tr(t"build-search-build-unavailable = That build is no longer available."))
            return
        build = await self._load_build(build_id)
        if build is None or build.submission_status is not BuildStatus.APPROVED:
            await event.notice(tr(t"build-search-build-unavailable = That build is no longer available."))
            return
        self._build_node = self._render_build(build)


def _build_card_failed(
    boundary: ui.ErrorBoundary[ComponentsV2Target, AppRequest],
) -> AppNode:
    return ui.stack(
        ui.note(tr(t"search-build-load-failed = Could not load this build.")),
        ui.actions(
            ui.action(tr(t"bot-submission-search-view-retry = Retry"), boundary.retry, key="search-build-retry"),
            key="search-build-retry-actions",
            overflow="menu",
        ),
    )


class _GroupedBuildDetail(ui.Component[ComponentsV2Target, AppRequest]):
    """A build's card and its records, for hosts without a full build view to offer them."""

    _records: widgets.Browser[RecordSearchHit, ComponentsV2Target, AppRequest] = ui.state(opaque=True)
    _show_records: bool = ui.state(False)
    _holder_id: int | None = ui.state(None)
    _holder_build: AppNode | None = ui.state(None, opaque=True)

    def __init__(
        self,
        hit: BuildSearchHit,
        *,
        load_build: BuildLoader | None,
        render_build: CardRenderer | None,
    ) -> None:
        self.hit = hit
        self._load_build = load_build
        self._render_build = render_build
        self._build_card = self._build_view(int(hit.source_id))
        self._records_label = tr(t"search-grouped-records = Records")
        self._records = widgets.Browser(
            ui.sources.ListSource(hit.records),
            key="search-records",
            identity=lambda record: record.source_id,
            label=lambda record: truncate_display_text(record.catalogue_name.inline, 80),
            summary=_record_line,
            detail=self._record_detail,
            pagination=ui.pages.auto(size=5),
            title=self._records_label,
        )

    def _build_view(self, build_id: int) -> AppNode:
        """A card that loads after the rest of the message."""
        loading = ui.note(tr(t"search-grouped-loading-build = Loading build…"))
        return ui.ErrorBoundary(ui.Suspense.load(partial(self._load_card, build_id), loading), _build_card_failed)

    async def _load_card(self, build_id: int) -> AppNode:
        if self._load_build is None or self._render_build is None:
            return ui.section(ui.paragraph(_detail_text(self.hit)), title=ui.heading(build_label(self.hit)))
        build = await self._load_build(build_id)
        if build is None or build.submission_status is not BuildStatus.APPROVED:
            return ui.note(tr(t"build-search-build-unavailable = That build is no longer available."))
        return self._render_build(build)

    @override
    def render(self) -> tuple[AppNode, ...]:
        if self._show_records and self._holder_id is None:
            return (
                self._records,
                ui.actions(
                    ui.action(
                        tr(t"search-grouped-build-details = Build details"),
                        self._back_to_build,
                        key="search-build-details",
                        mode=ui.NAVIGATION_MODE,
                    ),
                    key="search-build-detail-actions",
                    overflow="menu",
                ),
            )
        node = self._holder_build if self._holder_build is not None else self._build_card
        if self._holder_id is not None:
            return (
                node,
                ui.actions(
                    ui.action(
                        self._records_label,
                        self._back_to_records,
                        key="search-back-records",
                        mode=ui.NAVIGATION_MODE,
                    ),
                    key="search-holder-actions",
                    overflow="menu",
                ),
            )
        if self.hit.records:
            return (
                node,
                ui.actions(
                    ui.action(
                        self._records_label,
                        self._back_to_records,
                        key="search-show-records",
                        mode=ui.NAVIGATION_MODE,
                    ),
                    key="search-record-actions",
                    overflow="menu",
                ),
            )
        return (node,)

    def _record_detail(self, record: RecordSearchHit) -> AppNode:
        return RecordResults(
            record.catalogue_name.formal,
            RecordCriterion(record.criterion),
            record.holder_build_ids,
            self._open_holder,
            release=record.release.name(record.edition) if record.release else None,
            render_line=lambda line: _highlighted(record.evidence.highlight(line, "title", "subtitle")),
            current_holder=int(self.hit.source_id),
            details=(
                bool(record.metrics) and ui.paragraph(measurements_text(record.metrics)),
                ui.action_row(history_action(record.record_id, record.release)),
            ),
        )

    async def _open_holder(self, build_id: int, _event: ui.ActionEvent[AppRequest]) -> None:
        self._holder_id = build_id
        self._holder_build = self._build_view(build_id)

    async def _back_to_records(self, _event: ui.ActionEvent[AppRequest]) -> None:
        self._holder_id = None
        self._holder_build = None
        self._show_records = True

    async def _back_to_build(self, _event: ui.ActionEvent[AppRequest]) -> None:
        self._show_records = False


class SearchScreen(Screen[None, Any, RedstoneSquid]):
    """A resource-backed search workspace that ends when replaced or timed out."""

    policy = ResponseSpec(timeout=180, audience="public", session=SessionSpec("search"))

    def __init__(
        self,
        client: RedstoneSquid,
        request: SearchRequest,
        page: SearchPage,
        *,
        load_build: BuildLoader | None = None,
        render_build: CardRenderer | None = None,
        build_detail: BuildDetailFactory | None = None,
        open_holder: BuildOpener | None = None,
    ) -> None:
        self._build_detail = build_detail
        self._open_holder = open_holder
        self._site_url = client.notification_site_url
        request = replace(request, offset=request.offset if page.offset is None else page.offset, anchor=None)
        self._source = _SearchSource(client, request)
        self._load_build = load_build
        self._render_build = render_build
        title = tr(t"bot-submission-search-view-search-results = Search results")
        common_criterion = None
        if request.scope is SearchScope.RECORDS:
            title = tr(t"record-browse-title = Records")
            if isinstance(request.parsed_query, RecordQuery):
                criteria = CatalogueQuery(request.parsed_query).record_titles
                if criteria and len(criteria) == 1:
                    common_criterion = next(iter(criteria))
                    title += " · " + RECORD_CRITERIA[common_criterion]
        shared_filters = required_keywords(request.parsed_query or page.query)
        session = widgets.BrowseSession(
            self._source,
            identity=_hit_identity,
            pagination=ui.pages.numbered(size=request.page_size, adjustable=True, maximum=MAX_CATALOGUE_PAGE_SIZE),
            initial=_SearchBatch.from_page(request, page),
        )
        self._browser = widgets.Browser(
            session,
            key="search",
            label=lambda hit: _result_label(hit, request),
            # In record scope every build holds one, and its row is named after the record.
            emoji=lambda hit: (
                RECORD_MARKER
                if isinstance(hit, BuildSearchHit) and hit.holds_record and request.scope is SearchScope.BUILDS
                else None
            ),
            summary=lambda hit: _result_description(
                hit, request, common_criterion=common_criterion, shared_filters=shared_filters
            ),
            detail=self._detail,
            layout=self._layout,
            title=title,
            empty=(),
            copy=widgets.LoadingCopy(
                loading=tr(t"build-search-loading = Loading search results…"),
                failed=tr(t"build-search-load-failed = Could not load search results."),
            ),
        )

    @property
    def focus(self) -> SearchResultAnchor | None:
        """Return the opened build or record."""
        hit = self._browser.opened
        if isinstance(hit, BuildSearchHit | RecordSearchHit):
            return SearchResultAnchor(hit.resource_kind, hit.source_id)
        return None

    def restore_focus(self, anchor: SearchResultAnchor) -> bool:
        """Open the anchored result, returning whether this page has it."""
        for hit in self.hits:
            if hit.resource_kind == anchor.resource_kind and hit.source_id == anchor.source_id:
                self._browser.session.open(_hit_identity(hit))
                return True
        return False

    @property
    def request(self) -> SearchRequest:
        """Return the request currently displayed by the component."""
        return self._visible_window().request

    @property
    def page(self) -> SearchPage:
        """Return the current result page."""
        return self._visible_window().page

    @property
    def hits(self) -> tuple[SearchHit, ...]:
        """Return the results currently displayed."""
        return self._visible_window().items

    @property
    def can_go_back(self) -> bool:
        """Return whether an earlier page exists."""
        return self._visible_window().has_previous

    @property
    def can_go_forward(self) -> bool:
        """Return whether a later page exists."""
        return self._visible_window().has_next

    def _visible_window(self) -> _SearchBatch:
        """Keep the last loaded page visible while a fetch is pending or has failed."""
        current = self._browser.session.snapshot
        if current is None:
            message = "search browser has no visible batch"
            raise ui.errors.LayoutInvariantError(message)
        assert isinstance(current.loaded.batch, _SearchBatch)
        return current.loaded.batch

    def _detail(self, hit: SearchHit) -> AppNode:
        if (
            isinstance(hit, RecordSearchHit)
            and self._open_holder is not None
            and (not hit.build_id or len(hit.holder_build_ids) > 1)
        ):
            details: list[AppNode] = [ui.paragraph(line) for line in _holder_lines(hit)]
            details.append(ui.action_row(history_action(hit.record_id, hit.release)))
            if hit.matched_holder_id is not None and hit.metrics:
                details.insert(0, ui.paragraph(_detail_text(hit)).truncate())
            return RecordResults(
                hit.catalogue_name.formal,
                RecordCriterion(hit.criterion),
                hit.holder_build_ids,
                self._open_holder,
                release=hit.release.name(hit.edition) if hit.release else None,
                render_line=lambda line: _highlighted(hit.evidence.highlight(line, "title", "subtitle")),
                details=details,
            )
        if self._build_detail is None and isinstance(hit, BuildSearchHit) and self._source.base_request.group_by_build:
            # The nested browser owns its state; reading it while constructing the
            # detail must not make the outer browser recreate it on navigation.
            with untracked():
                return _GroupedBuildDetail(hit, load_build=self._load_build, render_build=self._render_build)
        return _SearchDetail(
            hit,
            load_build=self._load_build,
            render_build=self._render_build,
            build_detail=self._build_detail,
            site_url=self._site_url,
        )

    def _layout(
        self, view: widgets.BrowserView[SearchHit, ComponentsV2Target, AppRequest]
    ) -> ui.DocumentLike[ComponentsV2Target, AppRequest]:
        """Counts and indexing notices go above the results."""
        if view.loaded is None or view.opened is not None:
            return view.render()
        return ui.stack(view.heading(), *self._overview(view.loaded), *view.rows(), *view.feedback())

    def _overview(self, loaded: ui.sources.LoadedBatch[SearchHit]) -> tuple[AppNode, ...]:
        assert isinstance(loaded.batch, _SearchBatch)
        page = loaded.batch.page
        request = loaded.batch.request
        notes: list[ui.TextLike] = []
        if page.hits and (page.total_is_bounded or request.group_by_build):
            total = f"{page.total}+" if page.total_is_bounded else page.total
            if request.group_by_build and request.scope is SearchScope.BUILDS:
                notes.append(build_count(total))
            else:
                notes.append(
                    tr(
                        t"""
                        search-grouped-result-count = {{ $total ->
                            [one] {total} result
                           *[other] {total} results
                        }}
                        """
                    )
                )
        if page.records_indexing:
            notes.append(tr(t"search-records-indexing = Records are still being indexed."))
        elif not page.hits:
            notes.append(tr(t"build-search-no-results = No results match this query."))
        if request.scope is not SearchScope.METADATA and (hint := baseline_search_hint()):
            notes.append(hint)
        notes.extend(f"{ui.Tone.WARNING.status_marker}{item}" for item in page.warnings)
        return (ui.note(Text.join("\n", notes)),) if notes else ()

    @override
    def render(self) -> tuple[AppNode, ...]:
        return (self._browser,)


def _build_id(hit: SearchHit) -> int | None:
    if isinstance(hit, RecordSearchHit):
        return hit.build_id or None
    if isinstance(hit, BuildSearchHit) and hit.source_id.isdigit():
        return int(hit.source_id)
    return None


def _record_heading(hit: RecordSearchHit) -> AppNode:
    """Name the record a result matched above the holder build that it opens."""
    return ui.section(
        ui.note(hit.catalogue_name.formal.second_line) if hit.catalogue_name.formal.second_line else None,
        ui.action_row(history_action(hit.record_id, hit.release)),
        title=ui.heading(hit.catalogue_name.formal.first_line),
        accent=ui.Tone.SUCCESS,
    )


def _metadata_label(kind: str) -> ui.TextLike:
    match kind:
        case "restriction":
            return tr(t"bot-submission-search-view-restriction = Restriction")
        case "pattern":
            return tr(t"bot-submission-search-view-pattern = Pattern")
        case "showcase":
            return tr(t"bot-submission-search-view-showcase-tag = Community tag")
        case "creator":
            return tr(t"bot-submission-search-view-creator = Creator")
        case "version":
            return tr(t"bot-submission-search-view-version = Version")
        case "tag":
            return tr(t"bot-submission-search-view-tag = Tag")
        case _:
            return kind


def _record_line(record: RecordSearchHit, common_criterion: RecordCriterion | None = None) -> Text:
    """Show a record with its subtitle; many records share a title and differ only by restrictions."""
    title = record.catalogue_name.inline
    matches = list(record.evidence.matches)
    if common_criterion is not None and record.criterion == common_criterion:
        prefix = RECORD_CRITERIA[common_criterion].resolve() + " "
        if title.casefold().startswith(prefix.casefold()):
            marked = record.evidence.highlight(title, "title")
            offset = len(prefix)
            spans = tuple((max(0, start - offset), end - offset) for start, end in marked.spans if end > offset)
            return _highlighted(SearchText(title[offset:], spans))
    for match in record.evidence.matches:
        if match.field == "base_title" and match.spans:
            label = RECORD_CRITERIA[RecordCriterion(record.criterion)].resolve()
            if title.casefold().startswith(label.casefold()):
                matches.append(FieldMatch("title", title, ((0, len(label)),)))
    return _highlighted(SearchEvidence(tuple(matches)).highlight(title, "title"))


def _title(hit: BuildSearchHit | MetadataSearchHit) -> Text:
    if isinstance(hit, BuildSearchHit):
        return build_label(hit, render_name=_title_highlighter(hit))
    return _highlighted(hit.evidence.highlight(hit.title, "title"))


def _title_highlighter(hit: BuildSearchHit) -> Callable[[str], Text]:
    return lambda name: _highlighted(hit.evidence.highlight(name, "name", "title"))


def _match_note(hit: SearchHit, shared_filters: frozenset[tuple[str, str]]) -> Text | None:
    """Explain up to three clues beyond the heading, preferring exact and visible evidence."""
    heading = hit.title if isinstance(hit, MetadataSearchHit) else hit.catalogue_name.inline

    visible = {("title", heading)}
    if isinstance(hit, BuildSearchHit) and hit.given_name:
        visible.add(("name", hit.given_name))
    if isinstance(hit, RecordSearchHit) and heading.casefold().startswith(
        RECORD_CRITERIA[hit.criterion].resolve().casefold()
    ):
        visible.add(("base_title", hit.criterion.value))

    def preference(match: FieldMatch) -> tuple[float, bool, bool]:
        return -match.quality, (match.field, match.text) not in visible, match.holder_build_id is None

    # A translated label, its full title and the original title may all match one clue.
    selected: dict[str, FieldMatch] = {}
    for match in hit.evidence.matches:
        if not match.spans or (shared_filters and (match.field, normalize_text(match.text)) in shared_filters):
            continue
        clue = match.query_term or match.text
        previous = selected.get(clue)
        if previous is None or preference(match) < preference(previous):
            selected[clue] = match

    notes: list[Text] = []
    for match in selected.values():
        correction = match.query_term if match.close or match.method == "alias" else None
        if (match.field, match.text) in visible:
            if correction:
                start, end = match.spans[0]
                notes.append(Text(t"{correction} → {underline(match.text[start:end])}"))
            elif match.close:
                notes.append(tr(t"search-close-match = close spelling"))
        else:
            field = DEFAULT_FIELD_REGISTRY.stored(match.field)
            choices = VOCABULARY.get(field.vocabulary, {}) if field and field.vocabulary else {}
            value = underline(choices[match.text]) if match.text in choices else _excerpt(match)
            if correction:
                value = Text(t"{correction} → {value}")
            if match.holder_build_id is not None:
                label = tr(t"search-match-holder = Record-holding build")
                holder_id = str(match.holder_build_id)
                notes.append(Text(t"{label} #{holder_id} {value}"))
            else:
                label = DEFAULT_FIELD_REGISTRY.display_name(match.field)
                notes.append(Text(t"{label}: {value}"))
        if len(notes) == 3:
            break
    return "↳ " + Text.join(" · ", notes) if notes else None


_EXCERPT_CONTEXT = 30
_EXCERPT_LIMIT = 80


def _excerpt(match: FieldMatch) -> Text:
    """Highlight a matched value, cut around its first match when it is long, like a description."""
    text, spans = match.text, match.spans
    if len(text) > _EXCERPT_LIMIT and spans:
        start = max(0, spans[0][0] - _EXCERPT_CONTEXT)
        end = min(len(text), start + _EXCERPT_LIMIT)
        spans = tuple((max(a, start) - start, min(b, end) - start) for a, b in spans if a < end and b > start)
        text = ("…" if start else "") + text[start:end] + ("…" if end < len(match.text) else "")
        if start:
            spans = tuple((a + 1, b + 1) for a, b in spans)
    return _highlighted(SearchText(text, spans))


def _holder_lines(hit: RecordSearchHit) -> tuple[Text, ...]:
    lines: list[Text] = []
    for holder in hit.holders:
        line = build_row(holder.build_id, build_reference(holder))
        if holder.creators:
            line += " · " + ", ".join(creator.name for creator in holder.creators)
        lines.append(line)
    if not lines and hit.build_id:
        lines.append(build_row(hit.build_id, hit.build_title))
    return tuple(lines)


def _hit_label(hit: SearchHit) -> Text:
    if isinstance(hit, BuildSearchHit):
        return build_reference(hit)
    return Text(hit.title if isinstance(hit, MetadataSearchHit) else hit.catalogue_name.inline)


def _result_label(hit: SearchHit, request: SearchRequest) -> str:
    title = _hit_label(hit).resolve()
    if isinstance(hit, BuildSearchHit) and request.group_by_build:
        # Builds sharing this record can share the same heading; keep their picker labels distinct.
        if request.scope is SearchScope.RECORDS and hit.records:
            title = hit.records[0].catalogue_name.inline
        suffix = f" · #{hit.source_id}"
        return truncate_display_text(title, 80 - len(suffix)) + suffix
    return truncate_display_text(title, 80)


def _highlighted(value: SearchText) -> Text:
    parts: list[ui.TextLike] = []
    position = 0
    for start, end in value.spans:
        parts.extend((value.text[position:start], underline(value.text[start:end])))
        position = end
    parts.append(value.text[position:])
    return Text.join("", parts)


def _result_description(
    hit: SearchHit,
    request: SearchRequest,
    *,
    common_criterion: RecordCriterion | None = None,
    shared_filters: frozenset[tuple[str, str]] = frozenset(),
) -> ui.TextLike:
    """Describe a result with the same row as its catalogue entry, with matched words underlined."""
    if (
        isinstance(hit, BuildSearchHit)
        and request.group_by_build
        and request.scope is SearchScope.RECORDS
        and hit.records
    ):
        # The matching-records detail lists every title held by this build.
        record = hit.records[0]
        return build_row(hit.source_id, _record_line(record), note=_match_note(record, shared_filters))
    note = _match_note(hit, shared_filters)
    if isinstance(hit, BuildSearchHit):
        return build_row(
            hit.source_id,
            _title(hit),
            subtitle=build_subtitle(hit, render_name=_title_highlighter(hit)),
            dimensions=hit.dimensions,
            holds_record=hit.holds_record,
            note=note,
        )
    if isinstance(hit, RecordSearchHit):
        return catalogue_row(_record_line(hit, common_criterion), *record_result_line(hit), note)
    if isinstance(hit, SpanSearchHit):
        title = _highlighted(hit.evidence.highlight(hit.catalogue_name.inline, "title"))
        return catalogue_row(title, *span_lines(hit), note)
    return catalogue_row(_title(hit), _metadata_label(hit.metadata_kind), note)


def _detail_text(hit: SearchHit) -> ui.TextLike:
    if isinstance(hit, SpanSearchHit):
        return Text.join("\n", span_lines(hit))
    if isinstance(hit, RecordSearchHit):
        tags = ""
        build_title = hit.build_title
        build_id = hit.build_id
        criterion = RECORD_CRITERIA[RecordCriterion(hit.criterion)]
        version_scope = hit.release.name(hit.edition) if hit.release else VERSION_SCOPES[RecordVersionShortcut.ALL_TIME]
        fields = md_tr(
            t"""
            bot-submission-search-view-build-base-title =
                {{ "*" }}*Build**
                {build_title} ({build_id!s})
                {{ "*" }}*Record criterion**
                {criterion} · {version_scope}
            """,
        )
        if hit.metrics:
            metrics = measurements_text(hit.metrics)
            fields = md_tr(
                t"""
                bot-submission-search-view-metrics =
                    {fields}
                    {{ "*" }}*Metrics**
                    {metrics}
                """,
            )
        description = hit.catalogue_name.formal.second_line or ""
    elif isinstance(hit, BuildSearchHit):
        tags = ", ".join(tag for tag in hit.tags)
        status = hit.status
        fields = md_tr(
            t"""
            bot-submission-search-view-status =
                {{ "*" }}*Status**
                {status}
            """,
        )
        description = hit.description or ""
    else:
        tags = ", ".join(alias for alias in hit.aliases)
        kind = _metadata_label(hit.metadata_kind)
        fields = md_tr(
            t"""
            bot-submission-search-view-kind =
                {{ "*" }}*Kind**
                {kind}
            """,
        )
        description = hit.description or ""
    if tags:
        fields = md_tr(
            t"""
            bot-submission-search-view-tags =
                {fields}
                {{ "*" }}*Tags**
                {tags}
            """,
        )
    return md_tr(
        t"""
        bot-submission-search-view-value =
            {description}
            {fields}
        """,
    )
