"""Inspect record diagnostics, queue recomputation, and request exact categories."""

from collections.abc import Mapping
from dataclasses import KW_ONLY
from functools import partial
from typing import Any, Literal, override

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.app import RedstoneSquid
from squid.bot.catalogue.discovery import open_build
from squid.bot.catalogue.record_display import BuildOpener
from squid.bot.lookup import pick
from squid.bot.routes import AppNode, AppRequest
from squid.bot.ui import tr, truncate_display_text
from squid.bot.utils.permissions import Grants, requires_grant
from squid.core.builds.domain.models import BuildKind
from squid.core.catalogue.domain.title_terms import TITLE_TERMS
from squid.core.permissions.domain.catalogue import RECORD_ENTRY_INSPECT, RECORD_ENTRY_REBUILD
from squid.core.records.application import RecordMissingFacts, RecordNameDiagnostic
from squid.core.records.domain.categories import CategoryIdentity, DoorShape, ExtenderShape, FlightShape, PatternShape
from squid.core.records.domain.models import RECORD_KINDS
from squid.core.schematics.domain.flight import Flight
from squid.core.suggestions.domain import Suggestion
from squid.core.versions.domain import Edition
from squid.core.vocabulary import BUILD_KINDS, RECORD_FACTS
from squid_i18n import Text
from squid_ui.ext.discord import ActionEvent, PressEvent, ResponseSpec, ScopeKind, Screen, SessionSpec
from squid_ui.ext.discord.target_types import ComponentsV2Target

_QUEUED_NOTICE = tr(t"records-recompute-queued = Queued the record for recomputation.")
_LOADING = ui.status(tr(t"records-diagnostics-loading = Loading record diagnostics."))
_FAILED = tr(t"records-diagnostics-failed = Could not load these diagnostics.")


class RecordsScreen(Screen[None, Any, RedstoneSquid]):
    """Show record diagnostics and maintenance controls for one guild session.

    Three tabs cover the staff workflow. "Missing evidence" lists record categories
    that cannot be decided until their builds gain measurements, "Unrecognised titles"
    lists categories whose titles contain terms the title rules do not know, and
    "Recompute" recalculates records once either has been fixed.

    The grants held at open choose which tabs and forms are visible. Each maintenance
    action rechecks its node before invoking the record service.
    """

    client: RedstoneSquid
    _: KW_ONLY
    grants: Grants

    policy = ResponseSpec(
        timeout=300,
        session=SessionSpec("records", scope=ScopeKind.USER_GUILD),
    )

    _restrictions: tuple[Suggestion, ...] = ui.state(())

    @override
    def setup(self) -> None:
        self.open_build: BuildOpener = open_build
        """A host that already shows builds can open them in place."""
        inspects = RECORD_ENTRY_INSPECT in self.grants
        gaps = widgets.Browser[RecordMissingFacts, ComponentsV2Target, AppRequest](
            lambda: self.gaps.latest_value,
            key="evidence-gaps",
            identity=lambda gap: str(gap.record_id),
            label=lambda gap: truncate_display_text(gap.catalogue_name.inline, 80),
            summary=_gap_summary,
            detail=self._gap_detail,
            pagination=ui.pages.auto(size=15),
            title=tr(t"bot-submission-records-record-evidence-gaps = Records missing evidence"),
            empty=tr(t"records-no-evidence-gaps = Every active record has the evidence it needs."),
        )
        titles = widgets.Browser[RecordNameDiagnostic, ComponentsV2Target, AppRequest](
            lambda: self.titles.latest_value,
            key="title-issues",
            identity=lambda gap: str(gap.record_id),
            label=lambda gap: truncate_display_text(gap.title, 80),
            summary=lambda gap: gap.title,
            detail=lambda gap: self._diagnostic(
                gap.record_id,
                gap.title,
                ui.paragraph(Text.join("\n", (_diagnostic_text(item) for item in gap.diagnostics))).truncate(),
            ),
            pagination=ui.pages.auto(size=15),
            title=tr(t"bot-submission-records-record-title-diagnostics = Unrecognised record titles"),
            empty=tr(t"records-no-titles-need-review = Every active record title uses known terms."),
        )
        self._tabs = widgets.Tabs[ComponentsV2Target, AppRequest](
            (
                inspects
                and widgets.Tab(
                    "gaps",
                    tr(t"bot-submission-records-evidence-gaps = Missing evidence"),
                    lambda: (
                        ui.note(
                            tr(
                                t"records-gaps-purpose = Missing values could change who holds these records. "
                                t"Add them to the builds, then recompute."
                            )
                        ),
                        self.gaps.render(lambda _: gaps, loading=_LOADING, error=_FAILED),
                    ),
                ),
                inspects
                and widgets.Tab(
                    "titles",
                    tr(t"bot-submission-records-title-issues = Unrecognised titles"),
                    lambda: (
                        ui.note(
                            tr(
                                t"records-titles-purpose = These record titles contain unrecognized tags. "
                                t"Correct the build tags, then recompute the records."
                            )
                        ),
                        self.titles.render(lambda _: titles, loading=_LOADING, error=_FAILED),
                    ),
                ),
                widgets.Tab("maintenance", tr(t"records-maintenance-tools = Recompute"), self._maintenance_nodes),
            ),
            key="records-tabs",
            title=tr(t"bot-submission-records-records = Record tools"),
        )

    @ui.resource
    async def gaps(self) -> tuple[RecordMissingFacts, ...]:
        return tuple(await self.client.current_application().records.gaps())

    @ui.resource
    async def titles(self) -> tuple[RecordNameDiagnostic, ...]:
        return tuple(await self.client.current_application().records.title_gaps())

    def _gap_detail(self, gap: RecordMissingFacts) -> AppNode:
        needs = _needed_facts(gap)
        # A build occurs once per missing fact. Let the menu paginate all affected builds.
        builds = dict.fromkeys(gap.build_ids)
        return self._diagnostic(
            gap.record_id,
            gap.catalogue_name.inline,
            ui.paragraph(tr(t"records-gap-needs = Needs {needs} on these builds:")),
            ui.actions(
                *(
                    ui.action(
                        tr(t"records-gap-open-build = Open build #{build_id!s}"),
                        partial(self.open_build, build_id),
                    )
                    for build_id in builds
                ),
                overflow="menu_first" if len(builds) > 5 else "menu",
            ),
        )

    def _diagnostic(self, record_id: int, title: ui.TextLike, *body: AppNode) -> AppNode:
        return ui.section(
            *body,
            ui.note(tr(t"records-diagnostic-record-id = Record #{record_id!s}")),
            ui.actions(
                ui.action(
                    tr(t"records-recompute-category = Recompute category"),
                    partial(self._queue_category, record_id),
                ),
                overflow="menu",
            ),
            title=ui.heading(title),
        )

    @requires_grant(RECORD_ENTRY_INSPECT)
    async def _queue_category(self, record_id: int, event: ui.ActionEventView) -> None:
        queued = await self.client.current_application().records.request_recompute(record_id)
        await event.notice(_QUEUED_NOTICE if queued else tr(t"records-errors-record-not-found = Record not found."))

    @override
    def render(self) -> tuple[AppNode, ...]:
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
                ),
                RECORD_ENTRY_REBUILD in self.grants
                and ui.form_trigger(
                    tr(t"bot-submission-records-rebuild-records = Rebuild all records"),
                    _RebuildForm().spec(),
                    on_submit=self._rebuild,
                ),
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
                        ),
                        bool(self._restrictions)
                        and ui.action(
                            tr(t"records-apply-restrictions = Apply to existing category"),
                            self._choose_restricted_record,
                        ),
                        ui.form_trigger(
                            tr(t"records-exact-category = Look up exact category"),
                            _LookupForm().spec(),
                            on_submit=self._lookup,
                        ),
                        *(
                            ui.action(
                                _remove_label(item.label),
                                partial(self._remove_restriction, item.value),
                            )
                            for item in self._restrictions
                        ),
                        overflow=ui.semantic.ControlOverflow.WRAP,
                    ),
                )
                if RECORD_ENTRY_INSPECT in self.grants
                else ()
            ),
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

    async def _remove_restriction(self, value: str, _event: PressEvent[RedstoneSquid]) -> None:
        self._restrictions = tuple(item for item in self._restrictions if item.value != value)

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
        await self.client.current_application().records.restrict_record(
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
        if form.orientation in Flight.__members__:
            if size or patterns:
                await event.notice(tr(t"records-flight-no-size = Leave size and patterns blank for flying machines."))
                return
            shape = FlightShape(Flight[form.orientation])
        elif form.orientation == "Utility":
            if size:
                await event.notice(tr(t"records-utility-no-size = Leave size blank for utilities."))
                return
            shape = PatternShape(ids)
        elif form.orientation in ("Door", "Skydoor", "Trapdoor", "Entrance"):
            if not all(value.isascii() and value.isdecimal() for value in patterns):
                await event.notice(tr(t"records-door-pattern-ids = Enter door pattern IDs as whole numbers."))
                return
            orientation = "Skydoor" if form.orientation == "Trapdoor" else form.orientation
            door = DoorShape(size, orientation, ids)
            opening = door.opening
            if opening is None or min(opening) < 1:
                await event.notice(tr(t"records-invalid-opening = Enter a positive opening such as 3x3 or 3x3x2."))
                return
            shape = (
                PatternShape(ids, opening)
                if form.orientation == "Entrance"
                else DoorShape.at_opening(opening, orientation, ids)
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
        await self.client.current_application().records.lookup_or_materialize(
            identity, trapdoor=form.orientation == "Trapdoor"
        )
        await event.notice(tr(t"records-category-saved = Category saved. Records will update shortly."))

    @requires_grant(RECORD_ENTRY_REBUILD)
    async def _rebuild[ContextT](self, event: ui.SubmitEvent[ContextT]) -> None:
        form = _RebuildForm.from_submission(event)
        kind = form.kind
        kinds = (kind,) if kind is not None else RECORD_KINDS
        await self.client.current_application().record_administration.rebuild(kinds=kinds)
        self.gaps.invalidate()
        self.titles.invalidate()
        await event.notice(tr(t"records-refresh-done = Recomputed records."))


def _gap_summary(gap: RecordMissingFacts) -> ui.TextLike:
    title = gap.catalogue_name.inline
    needs = _needed_facts(gap)
    return tr(t"records-gap-summary = {title} · needs {needs}")


def _needed_facts(gap: RecordMissingFacts) -> Text:
    return Text.join(", ", [RECORD_FACTS[field] for field in dict.fromkeys(gap.fields)])


def _diagnostic_text(diagnostic: Mapping[str, str | list[str]]) -> str:
    """Prefer the stored explanation; older rows may carry only a code."""
    message = diagnostic.get("message")
    return f"- {message}" if isinstance(message, str) and message else f"- {diagnostic.get('code', 'unknown')}"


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
                ("Skydoor", tr(t"records-form-skydoor = Skydoor")),
                ("Trapdoor", tr(t"records-form-trapdoor = Trapdoor")),
                ("Entrance", tr(t"records-form-entrance = Entrance")),
                ("Utility", tr(t"records-form-utility = Utility")),
                ("Upward", tr(t"records-form-upward = Upward extender")),
                ("Downward", tr(t"records-form-downward = Downward extender")),
                ("Horizontal", tr(t"records-form-horizontal = Horizontal extender")),
                *(
                    (flight.name, tr(t"records-form-flight = {direction} flying machine"))
                    for flight in Flight
                    for direction in (TITLE_TERMS["orientation"][flight.lower().replace("-", " ")],)
                ),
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

    kind = ui.forms.ChoiceField[BuildKind, Literal[False]](
        label=tr(t"bot-submission-records-build-kind = Build kind"),
        required=False,
        options=tuple(
            ui.forms.ChoiceOption(kind.value, label, kind)
            for kind, label in BUILD_KINDS.items()
            if kind in RECORD_KINDS
        ),
    )
