"""Inspect record diagnostics, queue recomputation, and request exact categories."""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from functools import partial
from typing import Any, Literal, Protocol, override

import squid_ui as sl
import squid_ui.ext.discord as sd
import squid_ui_widgets as sp
from squid.bot.app import RedstoneSquid
from squid.bot.lookup import pick
from squid.bot.ui import tr, truncate_display_text
from squid.bot.utils.permissions import Grants, requires_grant
from squid.core.actors import ActingContext
from squid.core.permissions.domain.catalogue import RECORD_ENTRY_INSPECT, RECORD_ENTRY_REBUILD
from squid.core.records.application import RebuildSummary, RecordGap, RecordNameDiagnostic
from squid.core.records.domain import BuildKind
from squid.core.records.domain.categories import CategoryIdentity, DoorShape, ExtenderShape
from squid.core.suggestions.domain import Suggestion
from squid.core.versions.domain import Edition
from squid.core.vocabulary import RECORD_FACTS
from squid_i18n import Text, md_tr
from squid_ui.ext.discord.target_types import ComponentsV2Target


class RecordOperations(Protocol):
    """Record diagnostics and exact lookup operations."""

    async def gaps(self, *, kind: BuildKind | None = None, context: ActingContext) -> Sequence[RecordGap]: ...

    async def title_gaps(
        self, *, kind: BuildKind | None = None, context: ActingContext
    ) -> Sequence[RecordNameDiagnostic]: ...

    async def request_recompute(self, record_id: int, *, context: ActingContext) -> bool: ...

    async def lookup_or_materialize(self, identity: CategoryIdentity, *, context: ActingContext) -> int: ...

    async def restrict_record(self, record_id: int, restrictions: frozenset[int], *, context: ActingContext) -> int: ...


class RecordAdministration(Protocol):
    """Record rebuild operation exposed by the maintenance tab."""

    async def rebuild(
        self,
        *,
        context: ActingContext,
        kinds: Sequence[BuildKind],
    ) -> RebuildSummary: ...


_QUEUED_NOTICE = tr(t"records-recompute-queued = Queued the record for recomputation.")

type BuildOpener = Callable[[int, sl.ActionEvent], Awaitable[None]]


class _Diagnostics[ItemT](sl.Component[ComponentsV2Target, sd.Request[Any, RedstoneSquid]]):
    """A staff diagnostics list, loaded when placed."""

    _browser: sp.Browser[ItemT, ComponentsV2Target, sd.Request[Any, RedstoneSquid]] | None = sl.state(None, opaque=True)

    def __init__(
        self,
        load: Callable[[], Awaitable[Sequence[ItemT]]],
        browse: Callable[[Sequence[ItemT]], sp.Browser[ItemT, ComponentsV2Target, sd.Request[Any, RedstoneSquid]]],
    ) -> None:
        self._load = load
        self._browse = browse

    @override
    async def on_load(self) -> None:
        self._browser = self._browse(tuple(await self._load()))

    @override
    def render(self) -> sl.LayoutNode[ComponentsV2Target, sd.Request[Any, RedstoneSquid]]:
        assert self._browser is not None
        return self._browser

    @classmethod
    def tab(
        cls,
        load: Callable[[], Awaitable[Sequence[ItemT]]],
        browse: Callable[[Sequence[ItemT]], sp.Browser[ItemT, ComponentsV2Target, sd.Request[Any, RedstoneSquid]]],
    ) -> sl.LayoutNode[ComponentsV2Target, sd.Request[Any, RedstoneSquid]]:
        """A list that loads after the rest of the screen is shown and offers Retry if loading fails."""
        loading = sl.status(tr(t"records-diagnostics-loading = Loading record diagnostics."))
        return sl.ErrorBoundary(sl.Suspense(cls(load, browse), loading), cls._failed)

    @staticmethod
    def _failed(
        boundary: sl.ErrorBoundary[ComponentsV2Target, sd.Request[Any, RedstoneSquid]],
    ) -> sl.LayoutNode[ComponentsV2Target, sd.Request[Any, RedstoneSquid]]:
        return sl.stack(
            sl.status(tr(t"records-diagnostics-failed = Could not load these diagnostics."), tone=sl.Tone.DANGER),
            sl.actions(
                sl.action(tr(t"records-diagnostics-retry = Retry"), boundary.retry, key="diagnostics-retry"),
                key="diagnostics-retry-actions",
                overflow="menu",
            ),
        )


class RecordsScreen(sd.Screen[None, Any, RedstoneSquid]):
    """Show record diagnostics and maintenance controls for one guild session.

    Three tabs cover the staff workflow. "Missing evidence" lists record categories
    that cannot be decided until their builds gain measurements, "Unrecognised titles"
    lists categories whose titles contain terms the title rules do not know, and
    "Recompute" recalculates records once either has been fixed.

    The grants held at open choose which tabs and forms are visible. Each maintenance
    action rechecks its node before invoking the record service.
    """

    policy = sd.ResponseSpec(
        nav=sd.navigation_controls.page_jump_nav,
        timeout=300,
        session=sd.SessionSpec("records", scope=sd.ScopeKind.USER_GUILD),
    )

    _restrictions: tuple[Suggestion, ...] = sl.state(())
    _gaps: sl.LayoutNode[ComponentsV2Target, sd.Request[Any, RedstoneSquid]] | None = sl.state(None, opaque=True)
    _titles: sl.LayoutNode[ComponentsV2Target, sd.Request[Any, RedstoneSquid]] | None = sl.state(None, opaque=True)
    _tabs: sp.ComponentDriver[sp.TabsState, ComponentsV2Target, sd.Request[Any, RedstoneSquid]] | None = sl.state(
        None, opaque=True
    )

    def __init__(
        self,
        records: RecordOperations,
        administration: RecordAdministration,
        *,
        grants: Grants,
    ) -> None:
        self._records = records
        self._administration = administration
        self.grants = grants
        self.open_build: BuildOpener | None = None
        """Opens a build from a gap's details; set by a host that can show builds."""
        self._reload_diagnostics()

    def _reload_diagnostics(self) -> None:
        """Place fresh diagnostics lists, which load after the rest of the screen is shown."""
        if RECORD_ENTRY_INSPECT in self.grants:
            self._gaps = _Diagnostics.tab(
                lambda: self._records.gaps(context=ActingContext.current()), self._gap_browser
            )
            self._titles = _Diagnostics.tab(
                lambda: self._records.title_gaps(context=ActingContext.current()), self._title_browser
            )
        self._build_tabs()

    def _gap_browser(
        self, gaps: Sequence[RecordGap]
    ) -> sp.Browser[RecordGap, ComponentsV2Target, sd.Request[Any, RedstoneSquid]]:
        return sp.Browser(
            sl.sources.list_source(gaps),
            key="evidence-gaps",
            identity=lambda gap: str(gap.record_id),
            label=lambda gap: truncate_display_text(gap.catalogue_name.inline, 80),
            summary=_gap_summary,
            detail=self._gap_detail,
            fetch_size=15,
            title=tr(t"bot-submission-records-record-evidence-gaps = Records missing evidence"),
            empty=tr(t"records-no-evidence-gaps = Every active record has the evidence it needs."),
        )

    def _title_browser(
        self, titles: Sequence[RecordNameDiagnostic]
    ) -> sp.Browser[RecordNameDiagnostic, ComponentsV2Target, sd.Request[Any, RedstoneSquid]]:
        return sp.Browser(
            sl.sources.list_source(titles),
            key="title-issues",
            identity=lambda gap: str(gap.record_id),
            label=lambda gap: truncate_display_text(gap.title, 80),
            summary=lambda gap: gap.title,
            detail=lambda gap: sl.section(
                sl.paragraph(Text.join("\n", [_diagnostic_text(item) for item in gap.diagnostics])),
                sl.note(_record_note(gap.record_id)),
                sl.actions(
                    sl.action(
                        tr(t"records-recompute-category = Recompute category"),
                        partial(self._queue_category, gap.record_id),
                        key=f"recompute-{gap.record_id}",
                    ),
                    key="diagnostic-actions",
                    overflow="menu",
                ),
                title=sl.heading(gap.title),
            ),
            fetch_size=15,
            title=tr(t"bot-submission-records-record-title-diagnostics = Unrecognised record titles"),
            empty=tr(t"records-no-titles-need-review = Every active record title uses known terms."),
        )

    def _gap_detail(self, gap: RecordGap) -> sl.LayoutNode[ComponentsV2Target, sd.Request[Any, RedstoneSquid]]:
        needs = _needed_facts(gap)
        return sl.section(
            sl.paragraph(tr(t"records-gap-needs = Needs {needs} on these builds:")),
            sl.actions(
                *(
                    sl.action(
                        tr(t"records-gap-open-build = Open build #{build_id!s}"),
                        partial(self.open_build, build_id),
                        key=f"gap-build-{build_id}",
                    )
                    for build_id in dict.fromkeys(gap.build_ids[:5])
                ),
                key="gap-builds",
                overflow="menu",
            )
            if self.open_build is not None and gap.build_ids
            else sl.paragraph(", ".join(f"#{build_id}" for build_id in gap.build_ids)),
            sl.note(_record_note(gap.record_id)),
            sl.actions(
                sl.action(
                    tr(t"records-recompute-category = Recompute category"),
                    partial(self._queue_category, gap.record_id),
                    key=f"recompute-{gap.record_id}",
                ),
                key="diagnostic-actions",
                overflow="menu",
            ),
            title=sl.heading(gap.catalogue_name.inline),
        )

    @requires_grant(RECORD_ENTRY_INSPECT)
    async def _queue_category(self, record_id: int, event: sl.ActionEvent) -> None:
        queued = await self._records.request_recompute(record_id, context=ActingContext.current())
        await event.notice(_QUEUED_NOTICE if queued else tr(t"records-errors-record-not-found = Record not found."))

    def _build_tabs(self) -> None:
        tabs: list[sp.Tab[ComponentsV2Target, sd.Request[Any, RedstoneSquid]]] = []
        if self._gaps is not None and self._titles is not None:
            tabs.extend(
                (
                    sp.Tab(
                        "gaps",
                        tr(t"bot-submission-records-evidence-gaps = Missing evidence"),
                        (
                            sl.note(
                                tr(
                                    t"records-gaps-purpose = Missing values could change who holds these records. "
                                    t"Add them to the builds, then recompute."
                                )
                            ),
                            self._gaps,
                        ),
                    ),
                    sp.Tab(
                        "titles",
                        tr(t"bot-submission-records-title-issues = Unrecognised titles"),
                        (
                            sl.note(
                                tr(
                                    t"records-titles-purpose = These record titles contain unrecognized tags. "
                                    t"Correct the build tags, then recompute the records."
                                )
                            ),
                            self._titles,
                        ),
                    ),
                )
            )
        tabs.append(
            sp.Tab(
                "maintenance",
                tr(t"records-maintenance-tools = Recompute"),
                self._maintenance_nodes(),
            )
        )
        self._tabs = sp.Tabs(
            tabs,
            key="records-tabs",
            title=tr(t"bot-submission-records-records = Record tools"),
            initial_state=None if self._tabs is None else self._tabs.machine_state,
        )

    @override
    def render(self) -> tuple[sl.LayoutNode[ComponentsV2Target, sd.Request[Any, RedstoneSquid]], ...]:
        assert self._tabs is not None
        return (self._tabs,)

    def _maintenance_nodes(self) -> tuple[sl.LayoutNode[ComponentsV2Target, sd.Request[Any, RedstoneSquid]], ...]:
        if not (RECORD_ENTRY_INSPECT in self.grants or RECORD_ENTRY_REBUILD in self.grants):
            return (sl.note(tr(t"records-no-maintenance-actions = No maintenance actions are available.")),)
        return (
            sl.note(
                tr(
                    t"records-maintenance-purpose = Recalculate records after fixing builds or record rules. "
                    t"Current-version records follow the latest catalogued release for each edition."
                )
            ),
            sl.actions(
                RECORD_ENTRY_INSPECT in self.grants
                and sl.action(
                    tr(t"records-choose-definition = Recompute a category"),
                    self._choose_record,
                    key="definition",
                ),
                RECORD_ENTRY_REBUILD in self.grants
                and sl.form_trigger(
                    tr(t"bot-submission-records-rebuild-records = Rebuild all records"),
                    _RebuildForm().spec(),
                    key="rebuild",
                    on_submit=self._rebuild,
                ),
                key="maintenance-forms",
                overflow=sl.semantic.ControlOverflow.WRAP,
            ),
            *(
                (
                    sl.heading(tr(t"records-exact-heading = Category without a record")),
                    sl.note(
                        tr(
                            t"records-category-purpose = Choose restrictions, then apply them to an existing category or enter a new opening."
                        )
                    ),
                    sl.actions(
                        sl.action(
                            tr(t"records-choose-restriction = Add restriction"),
                            self._choose_restriction,
                            key="restriction",
                        ),
                        bool(self._restrictions)
                        and sl.action(
                            tr(t"records-apply-restrictions = Apply to existing category"),
                            self._choose_restricted_record,
                            key="restrict-record",
                        ),
                        sl.form_trigger(
                            tr(t"records-exact-category = Look up exact category"),
                            _LookupForm().spec(),
                            key="lookup",
                            on_submit=self._lookup,
                        ),
                        *(
                            sl.action(
                                _remove_label(item.label),
                                partial(self._remove_restriction, item.value),
                                key=f"restriction-{item.value}",
                            )
                            for item in self._restrictions
                        ),
                        key="exact-category",
                        overflow=sl.semantic.ControlOverflow.WRAP,
                    ),
                )
                if RECORD_ENTRY_INSPECT in self.grants
                else ()
            ),
        )

    @staticmethod
    def _kind_field[RequiredT: (Literal[True], Literal[False]) = Literal[True]](
        *, required: RequiredT = True
    ) -> sl.forms.ChoiceField[BuildKind, RequiredT]:
        return sl.forms.ChoiceField(
            key="kind",
            label=tr(t"bot-submission-records-build-kind = Build kind"),
            required=required,
            options=tuple(sl.forms.ChoiceOption(kind.value, kind.value.title(), kind) for kind in BuildKind),
        )

    async def _choose_restriction(self, event: sd.PressEvent[RedstoneSquid]) -> None:
        await pick(
            event,
            "restriction_ids",
            tr(t"records-choose-restriction = Add restriction"),
            self._restriction_picked,
        )

    async def _restriction_picked(self, _event: sd.ActionEvent, item: Suggestion) -> None:
        self._restrictions = (*(current for current in self._restrictions if current.value != item.value), item)
        self._build_tabs()

    async def _remove_restriction(self, value: str, _event: sd.PressEvent[RedstoneSquid]) -> None:
        self._restrictions = tuple(item for item in self._restrictions if item.value != value)
        self._build_tabs()

    async def _choose_record(self, event: sd.PressEvent[RedstoneSquid]) -> None:
        async def selected(source: sd.ActionEvent, item: Suggestion) -> None:
            await self._queue_category(int(item.value), source)

        await pick(
            event,
            "record_titles",
            tr(t"records-choose-definition = Recompute a category"),
            selected,
            confirm=tr(t"records-recompute-category = Recompute category"),
        )

    async def _choose_restricted_record(self, event: sd.PressEvent[RedstoneSquid]) -> None:
        await pick(
            event,
            "record_titles",
            tr(t"records-apply-restrictions = Apply to existing category"),
            self._restrict_record,
        )

    @requires_grant(RECORD_ENTRY_INSPECT)
    async def _restrict_record(self, event: sd.ActionEvent, item: Suggestion) -> None:
        count = await self._records.restrict_record(
            int(item.value), frozenset(int(tag.value) for tag in self._restrictions), context=ActingContext.current()
        )
        await event.notice(tr(t"records-lookup-queued = Saved the category and queued {count} records."))

    @requires_grant(RECORD_ENTRY_INSPECT)
    async def _lookup[ContextT](self, event: sl.SubmitEvent[ContextT]) -> None:
        form = _LookupForm.from_submission(event)
        patterns = tuple(value.strip() for value in (form.patterns or "").split(",") if value.strip())
        ids = tuple(sorted({int(value) for value in patterns if value.isascii() and value.isdecimal()}))
        size = form.size.strip().lower().replace("\N{MULTIPLICATION SIGN}", "x")
        if form.orientation in ("Door", "Trapdoor", "Skydoor"):
            if not all(value.isascii() and value.isdecimal() for value in patterns):
                await event.notice(tr(t"records-door-pattern-ids = Enter door pattern IDs as whole numbers."))
                return
            door = DoorShape(size, form.orientation, ids)
            opening = door.opening
            if opening is None or min(opening) < 1:
                await event.notice(tr(t"records-invalid-opening = Enter a positive opening such as 3x3 or 3x3x2."))
                return
            shape = DoorShape.at_opening(opening, form.orientation, ids)
        else:
            if not size.isdecimal() or int(size) < 1:
                await event.notice(tr(t"records-invalid-length = Enter the positive extension length in blocks."))
                return
            if ids and not all(value.isascii() and value.isdecimal() for value in patterns):
                await event.notice(tr(t"records-extender-patterns = Enter either pattern IDs or extender type names."))
                return
            shape = ExtenderShape(int(size), form.orientation, ids, () if ids else patterns or ("Regular",))
        identity = CategoryIdentity(
            shape, tuple(sorted(int(tag.value) for tag in self._restrictions)), edition=form.edition
        )
        count = await self._records.lookup_or_materialize(identity, context=ActingContext.current())
        await event.notice(tr(t"records-lookup-queued = Saved the category and queued {count} records."))

    @requires_grant(RECORD_ENTRY_REBUILD)
    async def _rebuild[ContextT](self, event: sl.SubmitEvent[ContextT]) -> None:
        form = _RebuildForm.from_submission(event)
        kind = form.kind
        kinds = (kind,) if kind is not None else (BuildKind.DOOR, BuildKind.EXTENDER)
        summary = await self._administration.rebuild(context=ActingContext.current(), kinds=kinds)
        self._reload_diagnostics()
        records, changed, retired, with_gaps = summary.records, summary.changed, summary.retired, summary.with_gaps
        await event.notice(
            md_tr(
                t"records-rebuild-summary = Recomputed {records} records with holders; {changed} changed, "
                t"{retired} retired, and {with_gaps} could change with more evidence.",
            )
        )


def _gap_summary(gap: RecordGap) -> sl.TextLike:
    title = gap.catalogue_name.inline
    needs = _needed_facts(gap)
    return tr(t"records-gap-summary = {title} · needs {needs}")


def _needed_facts(gap: RecordGap) -> Text:
    return Text.join(", ", [RECORD_FACTS[field] for field in dict.fromkeys(gap.fields)])


def _diagnostic_text(diagnostic: Mapping[str, str | list[str]]) -> str:
    """Prefer the stored explanation; older rows may carry only a code."""
    message = diagnostic.get("message")
    return f"- {message}" if isinstance(message, str) and message else f"- {diagnostic.get('code', 'unknown')}"


def _record_note(record_id: int) -> sl.TextLike:
    return tr(t"records-diagnostic-record-id = Record #{record_id!s}")


def _remove_label(label: sl.TextLike) -> sl.TextLike:
    return tr(t"records-remove-restriction = Remove {label}")


class _LookupForm(sl.forms.Form[sd.Request[Any, Any]]):
    title = tr(t"bot-submission-records-lookup-record-category = Lookup record category")

    edition = sl.forms.ChoiceField[Edition](
        label=tr(t"bot-version-tracking-edition = Edition"),
        default="Java",
        options=(
            sl.forms.ChoiceOption("java", tr(t"bot-version-tracking-java = Java"), "Java"),
            sl.forms.ChoiceOption("bedrock", tr(t"bot-version-tracking-bedrock = Bedrock"), "Bedrock"),
        ),
    )
    orientation = sl.forms.ChoiceField[str](
        label=tr(t"records-kind-orientation = Build kind and orientation"),
        options=tuple(
            sl.forms.ChoiceOption(value, label, value)
            for value, label in (
                ("Door", tr(t"records-form-door = Door")),
                ("Trapdoor", tr(t"records-form-trapdoor = Trapdoor")),
                ("Skydoor", tr(t"records-form-skydoor = Skydoor")),
                ("Upward", tr(t"records-form-upward = Upward extender")),
                ("Downward", tr(t"records-form-downward = Downward extender")),
                ("Horizontal", tr(t"records-form-horizontal = Horizontal extender")),
            )
        ),
    )
    size = sl.forms.TextField(label=tr(t"records-opening-length = Door opening or extender length"), maximum=100)
    patterns = sl.forms.TextField(
        label=tr(t"records-patterns = Pattern IDs or extender type names"), required=False, maximum=300
    )


class _RebuildForm(sl.forms.Form[sd.Request[Any, Any]]):
    title = tr(t"bot-submission-records-rebuild-records = Rebuild all records")

    kind = RecordsScreen._kind_field(required=False)
