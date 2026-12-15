"""Inspect record diagnostics, queue recomputation, and request exact categories."""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from functools import partial
from typing import Any, Literal, override

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.app import RedstoneSquid
from squid.bot.catalogue.record_display import BuildOpener
from squid.bot.lookup import pick
from squid.bot.routes import AppNode, AppRequest
from squid.bot.ui import tr, truncate_display_text
from squid.bot.utils.permissions import Grants, requires_grant
from squid.core.permissions.domain.catalogue import RECORD_ENTRY_INSPECT, RECORD_ENTRY_REBUILD
from squid.core.records.application import RecordGap, RecordNameDiagnostic
from squid.core.records.domain import BuildKind
from squid.core.records.domain.categories import CategoryIdentity, DoorShape, ExtenderShape, PatternShape
from squid.core.suggestions.domain import Suggestion
from squid.core.versions.domain import Edition
from squid.core.vocabulary import RECORD_FACTS
from squid_i18n import Text
from squid_ui.ext.discord import ActionEvent, PressEvent, ResponseSpec, ScopeKind, Screen, SessionSpec
from squid_ui.ext.discord.target_types import ComponentsV2Target

_QUEUED_NOTICE = tr(t"records-recompute-queued = Queued the record for recomputation.")


class _Diagnostics[ItemT](ui.Component[ComponentsV2Target, AppRequest]):
    """A staff diagnostics list, loaded when placed."""

    _browser: widgets.Browser[ItemT, ComponentsV2Target, AppRequest] | None = ui.state(None, opaque=True)

    def __init__(
        self,
        load: Callable[[], Awaitable[Sequence[ItemT]]],
        browse: Callable[[Sequence[ItemT]], widgets.Browser[ItemT, ComponentsV2Target, AppRequest]],
    ) -> None:
        self._load = load
        self._browse = browse

    @override
    async def on_load(self) -> None:
        self._browser = self._browse(tuple(await self._load()))

    @override
    def render(self) -> AppNode:
        assert self._browser is not None
        return self._browser

    @classmethod
    def tab(
        cls,
        load: Callable[[], Awaitable[Sequence[ItemT]]],
        browse: Callable[[Sequence[ItemT]], widgets.Browser[ItemT, ComponentsV2Target, AppRequest]],
    ) -> AppNode:
        """A list that loads after the rest of the screen is shown and offers Retry if loading fails."""
        loading = ui.status(tr(t"records-diagnostics-loading = Loading record diagnostics."))
        return ui.ErrorBoundary(ui.Suspense(cls(load, browse), loading), cls._failed)

    @staticmethod
    def _failed(
        boundary: ui.ErrorBoundary[ComponentsV2Target, AppRequest],
    ) -> AppNode:
        return ui.stack(
            ui.status(tr(t"records-diagnostics-failed = Could not load these diagnostics."), tone=ui.Tone.DANGER),
            ui.actions(
                ui.action(tr(t"records-diagnostics-retry = Retry"), boundary.retry, key="diagnostics-retry"),
                key="diagnostics-retry-actions",
                overflow="menu",
            ),
        )


class RecordsScreen(Screen[None, Any, RedstoneSquid]):
    """Show record diagnostics and maintenance controls for one guild session.

    Three tabs cover the staff workflow. "Missing evidence" lists record categories
    that cannot be decided until their builds gain measurements, "Unrecognised titles"
    lists categories whose titles contain terms the title rules do not know, and
    "Recompute" recalculates records once either has been fixed.

    The grants held at open choose which tabs and forms are visible. Each maintenance
    action rechecks its node before invoking the record service.
    """

    policy = ResponseSpec(
        timeout=300,
        session=SessionSpec("records", scope=ScopeKind.USER_GUILD),
    )

    _restrictions: tuple[Suggestion, ...] = ui.state(())
    _gaps: AppNode | None = ui.state(None, opaque=True)
    _titles: AppNode | None = ui.state(None, opaque=True)
    _tabs: widgets.ComponentDriver[widgets.TabsState, ComponentsV2Target, AppRequest] | None = ui.state(
        None, opaque=True
    )

    def __init__(
        self,
        client: RedstoneSquid,
        *,
        grants: Grants,
    ) -> None:
        self._client = client
        self.grants = grants
        self.open_build: BuildOpener | None = None
        """Opens a build from a gap's details; set by a host that can show builds."""
        self._reload_diagnostics()

    def _reload_diagnostics(self) -> None:
        """Place fresh diagnostics lists, which load after the rest of the screen is shown."""
        if RECORD_ENTRY_INSPECT in self.grants:
            self._gaps = _Diagnostics.tab(lambda: self._client.current_application().records.gaps(), self._gap_browser)
            self._titles = _Diagnostics.tab(
                lambda: self._client.current_application().records.title_gaps(), self._title_browser
            )
        self._build_tabs()

    def _gap_browser(self, gaps: Sequence[RecordGap]) -> widgets.Browser[RecordGap, ComponentsV2Target, AppRequest]:
        return widgets.Browser(
            ui.sources.list_source(gaps),
            key="evidence-gaps",
            identity=lambda gap: str(gap.record_id),
            label=lambda gap: truncate_display_text(gap.catalogue_name.inline, 80),
            summary=_gap_summary,
            detail=self._gap_detail,
            pagination=ui.pages.auto(size=15),
            title=tr(t"bot-submission-records-record-evidence-gaps = Records missing evidence"),
            empty=tr(t"records-no-evidence-gaps = Every active record has the evidence it needs."),
        )

    def _title_browser(
        self, titles: Sequence[RecordNameDiagnostic]
    ) -> widgets.Browser[RecordNameDiagnostic, ComponentsV2Target, AppRequest]:
        return widgets.Browser(
            ui.sources.list_source(titles),
            key="title-issues",
            identity=lambda gap: str(gap.record_id),
            label=lambda gap: truncate_display_text(gap.title, 80),
            summary=lambda gap: gap.title,
            detail=lambda gap: ui.section(
                ui.paragraph(Text.join("\n", [_diagnostic_text(item) for item in gap.diagnostics])),
                ui.note(_record_note(gap.record_id)),
                ui.actions(
                    ui.action(
                        tr(t"records-recompute-category = Recompute category"),
                        partial(self._queue_category, gap.record_id),
                        key=f"recompute-{gap.record_id}",
                    ),
                    key="diagnostic-actions",
                    overflow="menu",
                ),
                title=ui.heading(gap.title),
            ),
            pagination=ui.pages.auto(size=15),
            title=tr(t"bot-submission-records-record-title-diagnostics = Unrecognised record titles"),
            empty=tr(t"records-no-titles-need-review = Every active record title uses known terms."),
        )

    def _gap_detail(self, gap: RecordGap) -> AppNode:
        needs = _needed_facts(gap)
        return ui.section(
            ui.paragraph(tr(t"records-gap-needs = Needs {needs} on these builds:")),
            ui.actions(
                *(
                    ui.action(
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
            else ui.paragraph(", ".join(f"#{build_id}" for build_id in gap.build_ids)),
            ui.note(_record_note(gap.record_id)),
            ui.actions(
                ui.action(
                    tr(t"records-recompute-category = Recompute category"),
                    partial(self._queue_category, gap.record_id),
                    key=f"recompute-{gap.record_id}",
                ),
                key="diagnostic-actions",
                overflow="menu",
            ),
            title=ui.heading(gap.catalogue_name.inline),
        )

    @requires_grant(RECORD_ENTRY_INSPECT)
    async def _queue_category(self, record_id: int, event: ui.ActionEventView) -> None:
        queued = await self._client.current_application().records.request_recompute(record_id)
        await event.notice(_QUEUED_NOTICE if queued else tr(t"records-errors-record-not-found = Record not found."))

    def _build_tabs(self) -> None:
        tabs: list[widgets.Tab[ComponentsV2Target, AppRequest]] = []
        if self._gaps is not None and self._titles is not None:
            tabs.extend(
                (
                    widgets.Tab(
                        "gaps",
                        tr(t"bot-submission-records-evidence-gaps = Missing evidence"),
                        (
                            ui.note(
                                tr(
                                    t"records-gaps-purpose = Missing values could change who holds these records. "
                                    t"Add them to the builds, then recompute."
                                )
                            ),
                            self._gaps,
                        ),
                    ),
                    widgets.Tab(
                        "titles",
                        tr(t"bot-submission-records-title-issues = Unrecognised titles"),
                        (
                            ui.note(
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
            widgets.Tab(
                "maintenance",
                tr(t"records-maintenance-tools = Recompute"),
                self._maintenance_nodes(),
            )
        )
        self._tabs = widgets.Tabs(
            tabs,
            key="records-tabs",
            title=tr(t"bot-submission-records-records = Record tools"),
            initial_state=None if self._tabs is None else self._tabs.machine_state,
        )

    @override
    def render(self) -> tuple[AppNode, ...]:
        assert self._tabs is not None
        return (self._tabs,)

    def _maintenance_nodes(self) -> tuple[AppNode, ...]:
        if not (RECORD_ENTRY_INSPECT in self.grants or RECORD_ENTRY_REBUILD in self.grants):
            return (ui.note(tr(t"records-no-maintenance-actions = No maintenance actions are available.")),)
        return (
            ui.note(
                tr(
                    t"records-maintenance-purpose = Recalculate records after fixing builds or record rules. "
                    t"Current-version records follow the latest catalogued release for each edition."
                )
            ),
            ui.actions(
                RECORD_ENTRY_INSPECT in self.grants
                and ui.action(
                    tr(t"records-choose-definition = Recompute a category"),
                    self._choose_record,
                    key="definition",
                ),
                RECORD_ENTRY_REBUILD in self.grants
                and ui.form_trigger(
                    tr(t"bot-submission-records-rebuild-records = Rebuild all records"),
                    _RebuildForm().spec(),
                    key="rebuild",
                    on_submit=self._rebuild,
                ),
                key="maintenance-forms",
                overflow=ui.semantic.ControlOverflow.WRAP,
            ),
            *(
                (
                    ui.heading(tr(t"records-exact-heading = Category without a record")),
                    ui.note(
                        tr(
                            t"records-category-purpose = Choose restrictions, then apply them to an existing category or enter a new door size."
                        )
                    ),
                    ui.actions(
                        ui.action(
                            tr(t"records-choose-restriction = Add restriction"),
                            self._choose_restriction,
                            key="restriction",
                        ),
                        bool(self._restrictions)
                        and ui.action(
                            tr(t"records-apply-restrictions = Apply to existing category"),
                            self._choose_restricted_record,
                            key="restrict-record",
                        ),
                        ui.form_trigger(
                            tr(t"records-exact-category = Look up exact category"),
                            _LookupForm().spec(),
                            key="lookup",
                            on_submit=self._lookup,
                        ),
                        *(
                            ui.action(
                                _remove_label(item.label),
                                partial(self._remove_restriction, item.value),
                                key=f"restriction-{item.value}",
                            )
                            for item in self._restrictions
                        ),
                        key="exact-category",
                        overflow=ui.semantic.ControlOverflow.WRAP,
                    ),
                )
                if RECORD_ENTRY_INSPECT in self.grants
                else ()
            ),
        )

    @staticmethod
    def _kind_field[RequiredT: (Literal[True], Literal[False]) = Literal[True]](
        *, required: RequiredT = True
    ) -> ui.forms.ChoiceField[BuildKind, RequiredT]:
        return ui.forms.ChoiceField(
            key="kind",
            label=tr(t"bot-submission-records-build-kind = Build kind"),
            required=required,
            options=tuple(ui.forms.ChoiceOption(kind.value, kind.value.title(), kind) for kind in BuildKind),
        )

    async def _choose_restriction(self, event: PressEvent[RedstoneSquid]) -> None:
        await pick(
            event,
            "restriction_ids",
            tr(t"records-choose-restriction = Add restriction"),
            self._restriction_picked,
        )

    async def _restriction_picked(self, _event: ActionEvent, item: Suggestion) -> None:
        self._restrictions = (*(current for current in self._restrictions if current.value != item.value), item)
        self._build_tabs()

    async def _remove_restriction(self, value: str, _event: PressEvent[RedstoneSquid]) -> None:
        self._restrictions = tuple(item for item in self._restrictions if item.value != value)
        self._build_tabs()

    async def _choose_record(self, event: PressEvent[RedstoneSquid]) -> None:
        async def selected(source: ActionEvent, item: Suggestion) -> None:
            await self._queue_category(int(item.value), source)

        await pick(
            event,
            "record_titles",
            tr(t"records-choose-definition = Recompute a category"),
            selected,
            confirm=tr(t"records-recompute-category = Recompute category"),
        )

    async def _choose_restricted_record(self, event: PressEvent[RedstoneSquid]) -> None:
        await pick(
            event,
            "record_titles",
            tr(t"records-apply-restrictions = Apply to existing category"),
            self._restrict_record,
            confirm=tr(t"records-confirm-restrictions = Apply restrictions"),
        )

    @requires_grant(RECORD_ENTRY_INSPECT)
    async def _restrict_record(self, event: ActionEvent, item: Suggestion) -> None:
        await self._client.current_application().records.restrict_record(
            int(item.value), frozenset(int(tag.value) for tag in self._restrictions)
        )
        await event.notice(tr(t"records-category-saved = Category saved. Records will update shortly."))

    @requires_grant(RECORD_ENTRY_INSPECT)
    async def _lookup[ContextT](self, event: ui.SubmitEvent[ContextT]) -> None:
        form = _LookupForm.from_submission(event)
        patterns = tuple(value.strip() for value in (form.patterns or "").split(",") if value.strip())
        ids = tuple(sorted({int(value) for value in patterns if value.isascii() and value.isdecimal()}))
        size = (form.size or "").strip().lower().replace("\N{MULTIPLICATION SIGN}", "x")
        if form.orientation in ("Utility", "Entrance") and (not ids or len(ids) != len(patterns)):
            await event.notice(tr(t"records-need-pattern = Enter the pattern IDs for this category."))
            return
        if form.orientation == "Utility":
            if size:
                await event.notice(tr(t"records-utility-no-size = Leave size blank for utilities."))
                return
            shape = PatternShape(ids)
        elif form.orientation in ("Door", "Trapdoor", "Skydoor", "Entrance"):
            if not all(value.isascii() and value.isdecimal() for value in patterns):
                await event.notice(tr(t"records-door-pattern-ids = Enter door pattern IDs as whole numbers."))
                return
            door = DoorShape(size, form.orientation, ids)
            opening = door.opening
            if opening is None or min(opening) < 1:
                await event.notice(tr(t"records-invalid-opening = Enter a positive opening such as 3x3 or 3x3x2."))
                return
            shape = (
                PatternShape(ids, opening)
                if form.orientation == "Entrance"
                else DoorShape.at_opening(opening, form.orientation, ids)
            )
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
        await self._client.current_application().records.lookup_or_materialize(identity)
        await event.notice(tr(t"records-category-saved = Category saved. Records will update shortly."))

    @requires_grant(RECORD_ENTRY_REBUILD)
    async def _rebuild[ContextT](self, event: ui.SubmitEvent[ContextT]) -> None:
        form = _RebuildForm.from_submission(event)
        kind = form.kind
        kinds = (kind,) if kind is not None else tuple(BuildKind)
        await self._client.current_application().record_administration.rebuild(kinds=kinds)
        self._reload_diagnostics()
        await event.notice(tr(t"records-refresh-done = Recomputed records."))


def _gap_summary(gap: RecordGap) -> ui.TextLike:
    title = gap.catalogue_name.inline
    needs = _needed_facts(gap)
    return tr(t"records-gap-summary = {title} · needs {needs}")


def _needed_facts(gap: RecordGap) -> Text:
    return Text.join(", ", [RECORD_FACTS[field] for field in dict.fromkeys(gap.fields)])


def _diagnostic_text(diagnostic: Mapping[str, str | list[str]]) -> str:
    """Prefer the stored explanation; older rows may carry only a code."""
    message = diagnostic.get("message")
    return f"- {message}" if isinstance(message, str) and message else f"- {diagnostic.get('code', 'unknown')}"


def _record_note(record_id: int) -> ui.TextLike:
    return tr(t"records-diagnostic-record-id = Record #{record_id!s}")


def _remove_label(label: ui.TextLike) -> ui.TextLike:
    return tr(t"records-remove-restriction = Remove {label}")


class _LookupForm(ui.forms.Form[AppRequest]):
    title = tr(t"bot-submission-records-lookup-record-category = Lookup record category")

    edition = ui.forms.ChoiceField[Edition](
        label=tr(t"bot-version-tracking-edition = Edition"),
        default="Java",
        options=(
            ui.forms.ChoiceOption("java", tr(t"bot-version-tracking-java = Java"), "Java"),
            ui.forms.ChoiceOption("bedrock", tr(t"bot-version-tracking-bedrock = Bedrock"), "Bedrock"),
        ),
    )
    orientation = ui.forms.ChoiceField[str](
        label=tr(t"records-kind-orientation = Build kind and orientation"),
        options=tuple(
            ui.forms.ChoiceOption(value, label, value)
            for value, label in (
                ("Door", tr(t"records-form-door = Door")),
                ("Trapdoor", tr(t"records-form-trapdoor = Trapdoor")),
                ("Skydoor", tr(t"records-form-skydoor = Skydoor")),
                ("Entrance", tr(t"records-form-entrance = Entrance")),
                ("Utility", tr(t"records-form-utility = Utility")),
                ("Upward", tr(t"records-form-upward = Upward extender")),
                ("Downward", tr(t"records-form-downward = Downward extender")),
                ("Horizontal", tr(t"records-form-horizontal = Horizontal extender")),
            )
        ),
    )
    size = ui.forms.TextField(
        label=tr(t"records-opening-or-length = Opening size or extender length"), required=False, maximum=100
    )
    patterns = ui.forms.TextField(
        label=tr(t"records-patterns = Pattern IDs or extender type names"), required=False, maximum=300
    )


class _RebuildForm(ui.forms.Form[AppRequest]):
    title = tr(t"bot-submission-records-rebuild-records = Rebuild all records")

    kind = RecordsScreen._kind_field(required=False)
