"""Editing a build form's sections in Discord, shared by draft and saved-build editors.

A build form groups its fields into sections such as "Name and creators" or "Door size and door type"
(see `squid.core.builds.form`). An editor gathers them into the few parts its buttons open, such as
"Size, timing and version" (see EditorSection). A part opens either as a modal, when its fields fit
one (at most five typed fields), or as a separate private message (SectionEditorScreen). That message holds what a modal
cannot: paged select menus for catalogues of any size, and buttons such as Measure volume.

The code here does not know whether it edits a draft or a saved build. It reads and writes
through an `AnswerWorkspace`; the draft workspace saves each change at once, while a saved
build's workspace keeps changes until the user reviews and saves them.

The manifest stores a size as three fields, such as opening_width, opening_height, and
opening_depth; editors show and edit each triple as one "5 x 7 x 4" value (see DimensionGroup).
"""

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from functools import cached_property, partial
from itertools import batched
from typing import Any, Protocol, cast, override

import squid_ui as ui
from squid.bot.submission.parse import format_dimensions, parse_dimensions
from squid.bot.submission.ui.compatibility import CompatibilityEditor, summary
from squid.bot.submission.ui.credits import CreditEditor
from squid.bot.submission.ui.expandable_size import ExpansionScreen, expansion_summary, read_expansion, review_lines
from squid.bot.submission.ui.showcase_tags import ShowcaseTagEditor, read_answer, tags_text
from squid.bot.submission.ui.volume import VolumeScreen
from squid.core.builds.application.input import parse_build_ticks
from squid.core.builds.domain import FlyingMachineSpec, MediaLink, ShowcaseTag
from squid.core.builds.domain.community import CommunityTag
from squid.core.builds.domain.compatibility import BuildEditions
from squid.core.builds.domain.credits import read_credits
from squid.core.builds.domain.door_form import DoorFormKind
from squid.core.builds.domain.version_spec import VersionSpec
from squid.core.builds.form import ChoiceOption, FormField, FormManifest, FormSection, SubmissionOrigin, ValueKind
from squid.core.builds.form.fields import is_empty
from squid.core.errors import JSONValue, ValidationError
from squid.core.i18n import tr
from squid.core.submissions.application.credit_text import format_credit
from squid.core.submissions.domain.finalization import (
    SubmissionAttentionReason,
)
from squid.core.tags.official import OFFICIAL_TAGS
from squid_i18n import Text, md_tr
from squid_reactivity.transactions import Transaction
from squid_ui.content.text import TextLike, md
from squid_ui.ext.discord import (
    PressEvent,
    Request,
    ResponseSpec,
    Screen,
    ScreenNode,
    ScreenResultEvent,
    SessionSpec,
    SubmitEvent,
)
from squid_ui.ext.discord.limits import COMPONENT_LIMITS
from squid_ui.interactions import PressHandler

MAX_MODAL_FIELDS = COMPONENT_LIMITS.modal_components
MAX_INPUT = COMPONENT_LIMITS.text_input_value


_REQUIRED = md_tr(t"draft-editor-required = *Required*")

_MENU_OPTIONS = 25
"""Options one Discord select menu shows. Search only helps once a catalogue needs more."""

_VALUE_PREVIEW_LENGTH = 100
"""Longer answers, such as descriptions, are shortened in the summary rows."""

_LIST_PREVIEW_LENGTH = 800
"""Leave room for other fields beside long lists of links or tags."""


@dataclass(frozen=True, slots=True)
class DimensionGroup:
    """Three manifest fields edited as one "width x height x depth" input.

    The input accepts what parse_dimensions accepts: two or three numbers separated by x or *,
    with ? for an unknown value. A missing or unknown part is saved as unset; if the form
    requires that part, the summary flags it like any other required field.
    """

    key: str
    """The modal input key; it must not collide with a manifest field ID."""
    label: Text
    field_ids: tuple[str, str, str]
    """Width, height, and depth field IDs, in that order."""


DIMENSION_GROUPS = (
    DimensionGroup(
        "capture_size",
        tr(t"draft-editor-build-size = Build dimensions"),
        ("capture_width", "capture_height", "capture_depth"),
    ),
    DimensionGroup(
        "opening_size",
        tr(t"draft-editor-opening-size = Opening size"),
        ("opening_width", "opening_height", "opening_depth"),
    ),
    DimensionGroup(
        "tile_opening_size",
        tr(t"draft-editor-tile-opening-size = Door size of one tile"),
        ("tile_opening_width", "tile_opening_height", "tile_opening_depth"),
    ),
    DimensionGroup(
        "tile_size",
        tr(t"draft-editor-tile-size = Build size of one tile"),
        ("tile_width", "tile_height", "tile_depth"),
    ),
)


DETAIL_SESSION = SessionSpec("draft-detail")
"""Section and file editors share one session, so opening one closes the editor message already open."""


FILES_SECTION = "files"
"""The part holding how a schematic is shared, which a draft shows beside its files."""


@dataclass(frozen=True, slots=True)
class EditorSection:
    """One part of an editor: the form sections behind one of its buttons."""

    id: str
    title: TextLike
    parts: tuple[FormSection, ...]

    @property
    def fields(self) -> tuple[FormField, ...]:
        return tuple(field for part in self.parts for field in part.fields)


_SECTIONS: tuple[tuple[str, Text, frozenset[str]], ...] = (
    (
        "spec",
        tr(t"editor-section-spec = Size, timing and version"),
        frozenset(
            {
                "door_geometry",
                "door_timing",
                "entrance_opening",
                "extender_geometry",
                "extender_timing",
                "build_size",
                "versions",
            }
        ),
    ),
    ("tags", tr(t"editor-section-tags = Tags"), frozenset({"patterns", "tags"})),
    ("about", tr(t"editor-section-about = Name and credits"), frozenset({"identity", "links_location"})),
    (FILES_SECTION, tr(t"editor-section-files = Files and sharing"), frozenset({"publishing"})),
)
"""Each part's ID, button label and form sections."""


class AnswerWorkspace(Protocol):
    """The answers one editor changes, shared by every message that editor opens.

    `answers` includes the form's defaults; `stored_answers` holds only what was set, which a
    multi-page picker needs so it keeps choices from pages it is not showing.
    """

    @property
    def editing_saved_build(self) -> bool: ...

    @property
    def manifest(self) -> FormManifest: ...

    @property
    def origin(self) -> SubmissionOrigin:
        """The client the form is shown to, which decides some fields' visibility."""
        ...

    @property
    def category(self) -> str: ...

    @property
    def editions(self) -> BuildEditions: ...

    @property
    def answers(self) -> dict[str, JSONValue]: ...

    @property
    def stored_answers(self) -> Mapping[str, JSONValue]: ...

    @property
    def revision(self) -> int:
        """The revision a modal saves against, so a stale modal cannot overwrite a newer change."""
        ...

    @property
    def fields(self) -> tuple[FormField, ...]:
        """Fields visible for the current answers, in form order."""
        ...

    @property
    def sections(self) -> tuple[EditorSection, ...]:
        """The editor's parts reduced to their visible fields; parts with none are left out."""
        ...

    @property
    def editable(self) -> bool:
        """Whether the answers can still change; editor messages close themselves once they cannot."""
        ...

    @property
    def notice(self) -> TextLike:
        """An error from the last change, shown until the next change replaces it."""
        ...

    @property
    def option_sets(self) -> Mapping[str, tuple[ChoiceOption, ...]]:
        """Catalogue choices by option source, loaded by `load_options`."""
        ...

    def section(self, section_id: str) -> EditorSection | None: ...

    def history_actions(self) -> tuple[ui.semantic.Action[Request], ...]:
        """Undo and Redo for the changes made in this editor, for its messages' last row."""
        ...

    async def load_options(self, fields: Iterable[FormField]) -> None: ...

    async def save_values(
        self, transaction: Transaction, values: Mapping[str, JSONValue], *, base_revision: int | None = None
    ) -> None:
        """Change several answers as one step; a failure changes none of them and sets `notice`."""
        ...


class SectionEditorScreen(Screen[None]):
    """A private message for one section whose catalogue fields need paged selects.

    Typed fields in the section still use modals, from Edit buttons beside their values. Credits
    and showcase tag values have their own editors. Choices save immediately; Done only closes
    this message.
    """

    workspace: AnswerWorkspace
    section_id: str

    policy = ResponseSpec(audience="personal", timeout=600, live_updates=True, session=DETAIL_SESSION)
    picker_queries: Mapping[str, str] = ui.state({})
    form = ui.ref()

    @override
    def render(self) -> tuple[ScreenNode, ...]:
        ws = self.workspace
        section = ws.section(self.section_id)
        if (closed := closed_detail(self, ws)) is not None:
            return closed
        if section is None:
            return (ui.status(tr(t"draft-editor-section-gone = This section is no longer part of the form.")),)
        # Follow the form's field order: a picker where its field is, and each modal group where it starts.
        chunks = {chunk.fields[0].id: chunk for chunk in modal_chunks(section)}
        groups: list[ui.Conditional[ScreenNode]] = [
            node for field in section.fields for node in self._field(field, chunks.get(field.id))
        ]
        has_credits = any(field.value_kind is ValueKind.CREDIT_LIST for field in section.fields)
        return (
            ui.section(
                ui.heading(md(t"{section.title}")),
                bool(ws.notice) and ui.status(ws.notice, tone=ui.Tone.WARNING),
                # The credit list already pages to fit the space its section leaves.
                *(groups if has_credits else (ui.paginated(*groups, title=""),)),
                measures_volume(ws, section)
                and ui.action_row(ui.action(tr(t"volume-action = Measure volume"), self._measure)),
                ui.divider().keep_with_next(),
                done_row(self._done, *ws.history_actions()),
                accent=ui.AccentRole.BRAND,
                ref=self.form,
            ),
        )

    def _field(self, field: FormField, chunk: FormSection | None) -> Sequence[ui.Conditional[ScreenNode]]:
        """A field's own editor, or the modal group that starts with it. Other fields of a group show nothing."""
        ws = self.workspace
        section_answers = SectionAnswers(ws)
        answers = section_answers.answers
        if field.value_kind is ValueKind.COMPATIBILITY:
            return (ui.stack(*CompatibilityEditor(ws).render()).unbreakable(),)
        if field.value_kind is ValueKind.DOOR_EXPANSION:
            expansion = read_expansion(answers.get(field.id))
            header = Text.join(" ", (md(t"**{field.label}:**"), expansion_summary(expansion)))
            lines = [header, *(review_lines(ws, expansion) if expansion is not None else ())]
            return (
                ui.cluster(
                    ui.paragraph(Text.join("\n", lines)),
                    ui.action_row(ui.action(tr(t"expansion-edit = Edit other sizes"), self._edit_expansion)),
                    key="expansion",
                ).unbreakable(),
            )
        if field.option_source is not None:
            offered = (
                field.id != "tested_server"
                or bool(answers.get(field.id))
                or any(ws.editions.allows(option.edition) for option in ws.option_sets.get(field.option_source, ()))
            )
            return (offered and ui.scope(field.id, *self._picker(section_answers, field)).unbreakable(),)
        if field.value_kind is ValueKind.COMMUNITY_TAG_LIST:
            return self._community_tags(field, CommunityTag.read(answers.get(field.id, [])))
        if field.value_kind is ValueKind.CREDIT_LIST:
            credited = not is_empty(answers.get(field.id))
            return (
                ui.paragraph(md(t"**{field.label}**") if credited else section_answers.line(field)),
                CreditEditor(ws, field.id).keyed(field.id),
            )
        return (
            chunk is not None
            and ui.cluster(
                ui.paragraph(Text.join("\n", section_answers.lines(chunk.fields, show_empty=True))).truncate(),
                SectionModals(ws, chunk).controls(),
                key=f"chunk_{chunk.id}",
            ).unbreakable(),
        )

    def _community_tags(self, field: FormField, tags: tuple[CommunityTag, ...]) -> Sequence[ui.Conditional[ScreenNode]]:
        revision = self.workspace.revision
        return (
            *(
                ui.cluster(
                    ui.paragraph(md(t"**{tag.name}** · {tag.description}")),
                    ui.action_row(
                        ui.action(
                            tr(t"community-remove = Remove tag"),
                            partial(self._remove_tag, tags, tag, revision),
                        )
                    ),
                    key=f"tag-{tag.name}",
                ).unbreakable()
                for tag in tags
            ),
            len(tags) < 5
            and ui.action_row(
                ui.form_trigger(
                    tr(t"community-create = Create tag"),
                    ui.forms.FormSpec[Request](
                        field.label,
                        (
                            ui.forms.TextField(key="name", label=tr(t"community-name = Tag name"), maximum=80),
                            ui.forms.TextField(
                                key="description",
                                label=tr(t"community-usage = When should this tag be used?"),
                                maximum=300,
                            ),
                        ),
                    ),
                    on_submit=partial(self._create_tag, tags, revision),
                )
            ),
        )

    def _picker(self, answers: SectionAnswers, field: FormField) -> Sequence[ui.Conditional[ScreenNode]]:
        """A catalogue field's current choice and its option menus."""
        value = answers.answers.get(field.id)
        valued = field.value_kind is ValueKind.SHOWCASE_TAG_LIST
        selected = [tag.key for tag in read_answer(value)] if valued else _as_list(value)
        summary = md(t"**{field.label}**") if valued and selected else answers.line(field)
        removable = (
            field.id == "tested_server"
            and bool(selected)
            and not any(
                option.value in selected for option in self.workspace.option_sets.get("compatibility_servers", ())
            )
        )
        header = (
            ui.paragraph(summary).truncate(),
            bool(selected) and valued and ShowcaseTagEditor(self.workspace, field).keyed(field.id),
            removable
            and ui.action_row(ui.action(tr(t"draft-options-remove-server = Remove server"), self._remove_server)),
        )
        query = self.picker_queries.get(field.id, "")
        search = ui.form_trigger(
            tr(t"draft-options-search = Search choices"),
            ui.forms.FormSpec[Request](
                field.label,
                (
                    ui.forms.TextField(
                        key="query",
                        label=tr(t"draft-options-name = Name contains"),
                        required=False,
                        default=query,
                        maximum=100,
                    ),
                ),
            ),
            on_submit=partial(self._search_options, field.id),
        )
        options = self._matching_options(field, selected)
        controls = ui.action_row(
            search,
            bool(query)
            and ui.action(
                tr(t"draft-options-clear = Clear search"),
                partial(self._clear_search, field.id),
            ),
        )
        searchable = bool(query) or len(options) > _MENU_OPTIONS
        if not options:
            message = (
                tr(t"draft-options-empty = No matching choices. Clear the search to see all choices.")
                if query
                else tr(t"draft-options-unavailable = No choices are available.")
            )
            return (*header, ui.paragraph(message, key="pick"), bool(query) and controls)
        multiple = field.value_kind in {ValueKind.STRING_LIST, ValueKind.SHOWCASE_TAG_LIST}
        first = next((option.value for option in options if option.value in selected), None)
        label = field.label
        return (
            *header,
            searchable and controls,
            ui.choices(
                *(
                    ui.choice(
                        option.label,
                        key=option.value,
                        description=(
                            f"{option.build_count} · {option.description or option.label}"
                            if option.build_count is not None
                            else option.edition
                        ),
                    )
                    for option in options
                ),
                on_change=partial(self._select_value, field.id),
                selection=tuple(selected),
                key="pick",
                placeholder=tr(t"draft-editor-choose-field = Choose {label}…"),
                minimum=1 if field.required and not multiple else 0,
                maximum=len(set(selected).union(option.value for option in options)) if multiple else 1,
            ).windowed(
                initial=first,
                footer=tr(t"draft-editor-picker-other-pages = Choices on other pages are kept.") if multiple else None,
            ),
        )

    def _matching_options(self, field: FormField, selected: Sequence[str] = ()) -> tuple[ChoiceOption, ...]:
        query = self.picker_queries.get(field.id, "").casefold().strip()
        editions = self.workspace.editions
        form = self.workspace.answers.get("door_form")
        return tuple(
            option
            for option in self.workspace.option_sets.get(field.option_source or "", ())
            if option.value in selected
            or (
                editions.allows(option.edition)
                and (form is None or option.door_form in (None, form))
                and (not option.applies_to or self.workspace.category in option.applies_to)
            )
            if not query or query in option.label.casefold() or query in option.value.casefold()
        )

    async def _create_tag(self, tags: tuple[CommunityTag, ...], revision: int, event: SubmitEvent) -> None:
        values: list[JSONValue] = [tag.document() for tag in tags]
        name = " ".join(str(event.values["name"]).split())
        values.append({"name": name, "description": str(event.values["description"]).strip()})
        await self.workspace.save_values(event.transaction, {"new_community_tags": values}, base_revision=revision)
        if not self.workspace.notice:
            event.reveal(self.form, f"tag-{name}")

    async def _remove_tag(
        self, tags: tuple[CommunityTag, ...], removed: CommunityTag, revision: int, event: PressEvent
    ) -> None:
        await self.workspace.save_values(
            event.transaction,
            {"new_community_tags": [tag.document() for tag in tags if tag != removed]},
            base_revision=revision,
        )

    async def _remove_server(self, event: PressEvent) -> None:
        await self.workspace.save_values(event.transaction, {"tested_server": None})

    async def _search_options(self, field_id: str, event: SubmitEvent) -> None:
        self.picker_queries = {**self.picker_queries, field_id: str(event.values.get("query") or "").strip()}
        event.reveal(self.form, field_id, "pick")

    async def _clear_search(self, field_id: str, event: ui.ActionEventView) -> None:
        self.picker_queries = {**self.picker_queries, field_id: ""}
        event.reveal(self.form, field_id, "pick")

    async def _select_value(self, field_id: str, event: ui.ChoiceEvent) -> None:
        ws = self.workspace
        field = next(field for field in ws.fields if field.id == field_id)
        value: JSONValue
        if field.value_kind is ValueKind.SHOWCASE_TAG_LIST:
            # Picking only chooses keys; keep the values of tags that stay chosen.
            stored = {tag.key: tag for tag in read_answer(ws.stored_answers.get(field.id))}
            value = [stored.get(key, ShowcaseTag(key)).to_json() for key in event.selected]
        elif field.value_kind is ValueKind.STRING_LIST:
            value = list(event.selected)
        else:
            value = event.selected[0] if event.selected else None
        await ws.save_values(event.transaction, {field.id: value})

    async def _measure(self, event: PressEvent) -> None:
        await self.open_child(event, VolumeScreen(self.workspace), on_result=self._measurement_closed)

    async def _edit_expansion(self, event: PressEvent) -> None:
        await self.open_child(event, ExpansionScreen(self.workspace), on_result=self._measurement_closed)

    async def _measurement_closed(self, event: ScreenResultEvent[None]) -> None:
        """Measurement screens save through the shared workspace."""

    async def _done(self, event: PressEvent) -> None:
        self.complete(event, None)


def measures_volume(ws: AnswerWorkspace, section: EditorSection) -> bool:
    """Whether the section holds a single-size door's reported volume, which Door Rules measure.

    Such a section opens its own editor message, so Measure volume can sit beside its fields.
    """
    return (
        ws.category == "door"
        and ws.answers.get("door_form") in (None, DoorFormKind.FIXED)
        and any(field.id == "reported_volume" for field in section.fields)
    )


def closed_detail(screen: Screen[None], ws: AnswerWorkspace) -> tuple[ScreenNode, ...] | None:
    """The final view of an editor message once it is closed, or once its answers can no longer change."""
    if screen.outcome is not None:
        return (ui.status(tr(t"editor-detail-closed = Done. You can dismiss this message.")),)
    if not ws.editable:
        return (ui.status(tr(t"editor-detail-locked = These answers can no longer be edited here.")),)
    return None


def done_row(
    on_done: PressHandler[Request], *before: ui.Conditional[ui.semantic.Action[Request]]
) -> ui.semantic.Actions[Request]:
    """The closing controls of an editor message: any `before` actions, then a highlighted Done."""
    return ui.actions(
        *before,
        ui.action(tr(t"draft-editor-done = Done"), on_done, emphasis=ui.semantic.Emphasis.STRONG),
        overflow="menu",
    )


def editor_sections(manifest: FormManifest, category: str, fields: Iterable[FormField]) -> tuple[EditorSection, ...]:
    """The parts of an editor, reduced to `fields`; a form section no part names gets one of its own."""
    visible = {field.id for field in fields}
    parts = [
        FormSection(section.id, section.title, shown)
        for section in manifest.sections(category)
        if (shown := tuple(field for field in section.fields if field.id in visible))
    ]
    named = frozenset().union(*(ids for _, _, ids in _SECTIONS))
    sections = (
        *(EditorSection(key, title, tuple(part for part in parts if part.id in ids)) for key, title, ids in _SECTIONS),
        *(EditorSection(part.id, part.title, (part,)) for part in parts if part.id not in named),
    )
    return tuple(section for section in sections if section.parts)


class SectionAnswers:
    """Format sections from one set of answers and their form-wide validation result."""

    def __init__(self, workspace: AnswerWorkspace) -> None:
        self.workspace = workspace
        self.answers = workspace.answers

    @cached_property
    def errors(self) -> Mapping[str, str]:
        ws = self.workspace
        return ws.manifest.validate_answers(ws.category, self.answers, origin=ws.origin)

    def text(self, section: EditorSection, fields: Sequence[FormField] | None = None) -> Text:
        """A part's answers under its title; with `fields`, only those, including empty ones."""
        lines = self.lines(section.fields if fields is None else fields, show_empty=fields is not None)
        if not lines:
            lines = [md_tr(t"draft-editor-section-empty = *Empty*")]
        return Text.join("\n", (md(t"**{section.title}**"), *lines))

    def line(self, field: FormField) -> TextLike:
        """One field as its section editor shows it, including when empty."""
        return Text.join("\n", self.lines((field,), show_empty=True))

    def lines(self, fields: Sequence[FormField], *, show_empty: bool) -> list[TextLike]:
        groups = dimension_groups(fields)
        grouped = {field_id for group in groups for field_id in group.field_ids}
        lines: list[TextLike] = []
        for field in fields:
            group = next((group for group in groups if group.field_ids[0] == field.id), None)
            if group is not None:
                if (line := _dimensions_line(group, self.answers, self.errors, show_empty=show_empty)) is not None:
                    lines.append(line)
                continue
            if field.id in grouped:
                continue
            value = self.answers.get(field.id)
            if field.id.endswith("_approximate") and field.id not in self.errors:
                continue
            label = Text(t"{field.label}: ")
            if is_empty(value):
                if field.required:
                    lines.append(Text(t"{label}{ui.Tone.WARNING.status_marker}{_REQUIRED}"))
                elif show_empty:
                    lines.append(label + md_tr(t"draft-editor-not-set = *Not set*"))
                continue
            approximate = self.answers.get(f"{field.id}_approximate") is True
            line = label + ("≈" if approximate else "") + _value_text(self.workspace, field, value)
            if (reason := self.errors.get(field.id)) is not None:
                line = Text(t"{line} — {ui.Tone.WARNING.status_marker}{problem_text(reason)}")
            lines.append(line)
        return lines


def _dimensions_line(
    group: DimensionGroup, answers: Mapping[str, JSONValue], errors: Mapping[str, str], *, show_empty: bool
) -> TextLike | None:
    """Show a size as "Build dimensions: 5 x 7 x ?", flagging missing or invalid parts.

    Returns None for an empty optional size outside a section's own editor, like other empty
    optional fields.
    """
    values = tuple(answers.get(field_id) for field_id in group.field_ids)
    label = Text(t"{group.label}: ")
    reason = next((errors[field_id] for field_id in group.field_ids if field_id in errors), None)
    if all(value is None for value in values):
        if reason is not None:
            return Text(t"{label}{ui.Tone.WARNING.status_marker}{_REQUIRED}")
        return label + md_tr(t"draft-editor-not-set = *Not set*") if show_empty else None
    size = format_dimensions(tuple(value if isinstance(value, int) else None for value in values))
    if group.key == "capture_size" and answers.get("dimensions_approximate") is True:
        size = f"≈{size}"
    line = Text(t"{label}{size}")
    return line if reason is None else Text(t"{line} — {ui.Tone.WARNING.status_marker}{problem_text(reason)}")


def _value_text(ws: AnswerWorkspace, field: FormField, value: JSONValue) -> TextLike:
    """Show an answer the way the submitter chose it: option labels, Yes or No, and seconds."""
    if field.value_kind is ValueKind.COMPATIBILITY:
        return md(t"{summary(VersionSpec.from_json(value))}")
    if field.value_kind is ValueKind.DOOR_EXPANSION:
        return expansion_summary(read_expansion(value))
    if isinstance(value, bool):
        return tr(t"draft-editor-yes = Yes") if value else tr(t"draft-editor-no = No")
    labels = {option.value: option.label for option in field.options}
    if field.option_source is not None:
        labels = {
            option.value: OFFICIAL_TAGS.label(option.label) for option in ws.option_sets.get(field.option_source, ())
        }
    if field.value_kind is ValueKind.CREDIT_LIST:
        return md(t"{', '.join(format_credit(credit) for credit in read_credits(value))}")
    if field.value_kind is ValueKind.SHOWCASE_TAG_LIST:
        options = {option.value: option for option in ws.option_sets.get(field.option_source or "", ())}
        return tags_text(read_answer(value), options)
    if field.value_kind is ValueKind.COMMUNITY_TAG_LIST:
        return md(t"{', '.join(tag.name for tag in CommunityTag.read(value))}")
    if field.value_kind is ValueKind.LINK_LIST:
        urls = [link.url for link in _links(value)]
        joined = ", ".join(urls)
        if len(joined) > _LIST_PREVIEW_LENGTH:
            count = len(urls)
            first = ui.text.trim(urls[0], _LIST_PREVIEW_LENGTH)
            if count == 1:
                return md(t"{first}")
            return tr(t"build-card-links-first = {count} links — first: {first}")
        return md(t"{joined}")
    if field.value_kind is ValueKind.MOVEMENT_MODE_LIST:
        return md(t"{ui.text.trim('; '.join(_mode_lines(value)), _LIST_PREVIEW_LENGTH)}")
    if isinstance(value, list):
        joined = ", ".join(labels.get(str(item), str(item)) for item in value)
        return md(t"{(ui.text.trim(joined, _LIST_PREVIEW_LENGTH))}")
    if field.value_kind is ValueKind.GAME_TICKS and isinstance(value, int):
        return Text(t"{_seconds(value)}")
    text = labels.get(str(value), str(value)).replace("\n", " ")
    if len(text) > _VALUE_PREVIEW_LENGTH:
        text = text[: _VALUE_PREVIEW_LENGTH - 1].rstrip() + "…"
    return md(t"{text}")


class SectionModals:
    """Edit a group of answers against the revision used to prefill the controls."""

    def __init__(self, workspace: AnswerWorkspace, chunk: FormSection) -> None:
        self.workspace = workspace
        self.chunk = chunk
        self.revision = workspace.revision
        self.answers = workspace.answers
        self.groups = dimension_groups(chunk.fields)
        self.parts: dict[str, ui.forms.TextParts] = {}
        grouped = {field_id: group for group in self.groups for field_id in group.field_ids}
        editing = workspace.editing_saved_build
        entries: list[ui.forms.FormField[Any, Any]] = []
        self.pages: list[ui.forms.FormSpec[Request]] = []
        for field in chunk.fields:
            if group := grouped.get(field.id):
                if group.field_ids[0] == field.id:
                    entries.append(_dimensions_entry(group, chunk.fields, self.answers, editing=editing))
                continue
            entry = _form_entry(field, self.answers.get(field.id), editing=editing)
            if not isinstance(entry, ui.forms.TextField) or len(entry.default or "") <= MAX_INPUT:
                entries.append(entry)
                continue
            parts = ui.forms.TextParts.from_field(
                entry,
                limit=MAX_INPUT,
                lines=field.repeatable or field.value_kind in (ValueKind.LINK_LIST, ValueKind.MOVEMENT_MODE_LIST),
            )
            self.parts[field.id] = parts
            batches = tuple(batched(parts.fields, MAX_MODAL_FIELDS, strict=False))
            for index, batch in enumerate(batches, 1):
                title = field.label if len(batches) == 1 else f"{field.label} ({index}/{len(batches)})"
                self.pages.append(ui.forms.FormSpec[Request](title, batch, on_submit=self.submit))
        if entries:
            ordinary_title = (
                chunk.title[: COMPONENT_LIMITS.modal_title]
                if not self.pages
                else tr(t"draft-editor-other-fields = Other fields")
            )
            self.pages.append(ui.forms.FormSpec[Request](ordinary_title, tuple(entries), on_submit=self.submit))

    def controls(self, *, label: TextLike | None = None) -> ScreenNode:
        if len(self.pages) == 1:
            return ui.action_row(
                ui.form_trigger(label if label is not None else tr(t"draft-editor-edit = Edit"), self.pages[0])
            )
        if len(self.pages) > COMPONENT_LIMITS.row_buttons:
            return ui.choices(
                *(ui.choice(page.title, key=i) for i, page in enumerate(self.pages)),
                on_change=self._choose,
                placeholder=tr(t"draft-editor-choose-part = Choose what to edit…"),
            ).windowed()
        return ui.action_row(*(ui.form_trigger(page.title, page) for page in self.pages))

    async def _choose(self, event: ui.ChoiceEvent[Request, int]) -> None:
        index = event.selected[0]
        await event.present_form(self.pages[index], key=f"draft-{self.chunk.id}-{index}")

    async def submit(self, event: SubmitEvent) -> None:
        changes = dict(event.changes)
        for key, split in self.parts.items():
            if any(part.key in changes for part in split.fields):
                changes[key] = split.apply(changes) or None
        values: dict[str, JSONValue] = {}
        for group in self.groups:
            if group.key in changes:
                raw = changes[group.key]
                dimensions = parse_dimensions(str(raw)) if raw else (None, None, None)
                values.update(zip(group.field_ids, dimensions, strict=True))
        for field in self.chunk.fields:
            if field.id not in changes:
                continue
            raw = changes[field.id]
            if field.value_kind is ValueKind.STRING_LIST:
                values[field.id] = [line.strip() for line in str(raw or "").splitlines() if line.strip()]
            elif field.value_kind is ValueKind.LINK_LIST:
                values[field.id] = _link_lines(str(raw or ""), self.answers.get(field.id))
            elif field.value_kind is ValueKind.MOVEMENT_MODE_LIST:
                values[field.id] = _mode_values(str(raw or ""))
            else:
                values[field.id] = cast(JSONValue, raw)
        await self.workspace.save_values(event.transaction, values, base_revision=self.revision)


def _parse_ticks(value: str, *, allow_negative: bool) -> int:
    try:
        return parse_build_ticks(value, allow_negative=allow_negative)
    except ValidationError as error:
        # Keep the translated message instead of the exception's English log text.
        raise ui.forms.FormValueError(error.message) from error


def _form_entry(field: FormField, value: JSONValue, *, editing: bool = False) -> ui.forms.FormField[Any, Any]:
    """Build the modal input for one manifest field, prefilled with its saved value.

    Discord marks required inputs itself, so labels carry no "(required)" suffix.
    """
    required = field.required and not editing
    label = field.label[: COMPONENT_LIMITS.label_text]
    help_text = field.help_text or (field.label if label != field.label else None)
    description = help_text[: COMPONENT_LIMITS.label_description] if help_text else None
    if field.options or field.value_kind is ValueKind.BOOLEAN:
        options: tuple[ui.forms.ChoiceOption[JSONValue], ...] = (
            tuple(ui.forms.ChoiceOption(option.value, option.label, option.value) for option in field.options)
            if field.options
            else (
                ui.forms.ChoiceOption("true", tr(t"draft-editor-yes = Yes"), value=True),
                ui.forms.ChoiceOption("false", tr(t"draft-editor-no = No"), value=False),
            )
        )
        if editing and isinstance(value, str) and value and all(option.value != value for option in options):
            options += (ui.forms.ChoiceOption[JSONValue]("__saved__", value, value),)
        return ui.forms.ChoiceField[JSONValue, Any](
            key=field.id, label=label, description=description, required=required, default=value, options=options
        )
    if field.value_kind is ValueKind.LINK_LIST:
        urls = "\n".join(link.url for link in _links(value))
        return ui.forms.TextAreaField[Any](
            key=field.id,
            label=label,
            description=description,
            required=required,
            maximum=MAX_INPUT,
            default=urls,
            placeholder=tr(t"draft-editor-one-per-line = One per line"),
        )
    if field.value_kind is ValueKind.MOVEMENT_MODE_LIST:
        return ui.forms.TextAreaField[Any](
            key=field.id,
            label=label,
            description=description,
            required=required,
            maximum=MAX_INPUT,
            default="\n".join(_mode_lines(value)),
            placeholder=tr(t"draft-editor-movement = One per line, as X Y Z: 0 0 1 in 10gt, push 12, pinhole 18"),
        )
    if field.value_kind is ValueKind.GAME_TICKS:
        return ui.forms.DurationField[Any](
            key=field.id,
            label=label,
            description=description,
            required=required,
            default=cast(int | None, value),
            placeholder=tr(t"build-editor-ticks-placeholder = 30gt, 15rt, or 1.5s"),
            parser=partial(_parse_ticks, allow_negative=editing),
            formatter=_seconds,
        )
    if field.value_kind is ValueKind.INTEGER:
        return ui.forms.IntField[Any](
            key=field.id,
            label=label,
            description=description,
            required=required,
            default=cast(int | None, value),
            minimum=None if editing else cast(int | None, field.constraints.minimum),
            maximum=None if editing else cast(int | None, field.constraints.maximum),
        )
    if field.value_kind is ValueKind.NUMBER:
        return ui.forms.FloatField[Any](
            key=field.id,
            label=label,
            description=description,
            required=required,
            default=cast(float | None, value),
            minimum=None if editing else field.constraints.minimum,
            maximum=None if editing else field.constraints.maximum,
        )
    if field.repeatable:
        return ui.forms.TextAreaField[Any](
            key=field.id,
            label=label,
            description=description,
            required=required,
            maximum=MAX_INPUT,
            default="\n".join(_as_list(value)),
            placeholder=tr(t"draft-editor-one-per-line = One per line"),
        )
    maximum = MAX_INPUT if editing else min(MAX_INPUT, field.constraints.max_length or MAX_INPUT)
    if isinstance(value, str):
        # Older answers can exceed a current limit. Let the reader correct the whole value.
        maximum = max(maximum, min(len(value), MAX_INPUT))
    # Short answers such as a name fit on one line; longer ones get a multi-line box.
    text_field = (
        ui.forms.TextField[Any] if (field.constraints.max_length or MAX_INPUT) <= 200 else ui.forms.TextAreaField[Any]
    )
    return text_field(
        key=field.id,
        label=label,
        description=description,
        required=required,
        maximum=maximum,
        default=value if isinstance(value, str) else None,
    )


@dataclass(frozen=True, slots=True)
class _DimensionsField(ui.forms.TextField[Any]):
    """A size typed as "5x7x4"; parsing only checks the format and keeps the text."""

    @override
    def parse(self, raw: object) -> str | None:
        if self._optional(raw):
            return None
        text = str(raw).strip()
        try:
            parse_dimensions(text)
        except ValueError as error:
            message = tr(
                t"draft-editor-size-format = Enter the size as width x height x depth, such as 5x7x4. "
                t"Use ? for a value you don't know."
            )
            raise ui.forms.FormValueError(message) from error
        return text


def dimension_groups(fields: Sequence[FormField]) -> tuple[DimensionGroup, ...]:
    """Return the size groups whose three fields are all among fields."""
    present = {field.id for field in fields}
    return tuple(group for group in DIMENSION_GROUPS if present.issuperset(group.field_ids))


def _dimensions_entry(
    group: DimensionGroup, fields: Sequence[FormField], answers: Mapping[str, JSONValue], *, editing: bool = False
) -> ui.forms.FormField[Any, Any]:
    """Build the single modal input for a size, prefilled as "5 x 7 x ?"."""
    values = tuple(answers.get(field_id) for field_id in group.field_ids)
    return _DimensionsField(
        key=group.key,
        label=group.label,
        description=tr(t"draft-editor-size-help = Width x height x depth in blocks. Use ? for a value you don't know."),
        required=not editing and any(field.required for field in fields if field.id in group.field_ids),
        default=None
        if all(value is None for value in values)
        else format_dimensions(tuple(value if isinstance(value, int) else None for value in values)),
        placeholder="5x7x4",
    )


def field_names(manifest: FormManifest, category: str, field_ids: Iterable[str]) -> Text:
    """Join field labels for a sentence, naming each group of dimensions once."""
    labels = {field.id: field.label for field in manifest.fields_for(category)}
    names: list[TextLike] = []
    for field_id in field_ids:
        group = next((group for group in DIMENSION_GROUPS if field_id in group.field_ids), None)
        name = group.label if group is not None else md(t"{(labels.get(field_id, field_id))}")
        if name not in names:
            names.append(name)
    return Text.join(", ", names)


def modal_chunks(section: EditorSection) -> tuple[FormSection, ...]:
    """The modals for a part's typed fields, never mixing form sections; catalogue fields are left out."""
    return tuple(chunk for part in section.parts for chunk in _split_section(part))


def _split_section(section: FormSection) -> tuple[FormSection, ...]:
    """Split a form section's typed fields into the fewest even modal-sized groups."""
    typed = tuple(
        field
        for field in section.fields
        if field.option_source is None
        and field.value_kind not in {ValueKind.CREDIT_LIST, ValueKind.COMMUNITY_TAG_LIST, ValueKind.DOOR_EXPANSION}
    )
    # Even groups keep related fields together, such as three opening and three closing timings.
    if not typed:
        return ()
    grouped = {field_id: group for group in dimension_groups(typed) for field_id in group.field_ids}
    units: list[tuple[FormField, ...]] = []
    for field in typed:
        if group := grouped.get(field.id):
            if group.field_ids[0] == field.id:
                units.append(tuple(item for item in typed if item.id in group.field_ids))
        else:
            units.append((field,))
    count = -(-len(units) // MAX_MODAL_FIELDS)
    size = -(-len(units) // count)
    return tuple(
        FormSection(
            f"{section.id}_{index}",
            section.title if count == 1 else f"{section.title} ({index + 1})",
            tuple(field for unit in batch for field in unit),
        )
        for index, batch in enumerate(batched(units, size, strict=False))
    )


def problem_text(reason: str) -> Text:
    """Describe why a field's value cannot be accepted, as a short phrase after its value."""
    match reason:
        case SubmissionAttentionReason.REQUIRED:
            return tr(t"draft-editor-problem-required = Required")
        case SubmissionAttentionReason.REQUIRED_VALUE:
            return tr(t"draft-editor-problem-required-value = Must be confirmed")
        case SubmissionAttentionReason.BELOW_MINIMUM:
            return tr(t"draft-editor-problem-below-minimum = Too small")
        case SubmissionAttentionReason.ABOVE_MAXIMUM:
            return tr(t"draft-editor-problem-above-maximum = Too large")
        case SubmissionAttentionReason.TOO_SHORT:
            return tr(t"draft-editor-problem-too-short = Too short")
        case SubmissionAttentionReason.TOO_LONG:
            return tr(t"draft-editor-problem-too-long = Too long")
        case SubmissionAttentionReason.TOO_FEW_ITEMS:
            return tr(t"draft-editor-problem-too-few-items = Needs more entries")
        case SubmissionAttentionReason.TOO_MANY_ITEMS:
            return tr(t"draft-editor-problem-too-many-items = Too many entries")
        case SubmissionAttentionReason.INCOMPATIBLE_EDITION:
            return tr(
                t"draft-editor-tag-edition-conflict = Remove the incompatible tag or change the Minecraft edition."
            )
        case SubmissionAttentionReason.UNKNOWN_OPTION:
            return tr(t"draft-editor-problem-unknown-option = No longer available, choose again")
        case SubmissionAttentionReason.UNKNOWN_FIELD:
            return tr(t"draft-editor-problem-unknown-field = No longer part of the form")
        case _:
            return tr(t"draft-editor-problem-wrong-type = Not a valid value, enter it again")


def _seconds(ticks: int) -> str:
    """Format game ticks as exact seconds for a form to prefill, such as 30 as "1.5s"."""
    return f"{(Decimal(ticks) / 20).normalize():f}s"


def _as_list(value: JSONValue) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value]
    return [] if value is None else [str(value)]


def _links(value: JSONValue) -> tuple[MediaLink, ...]:
    try:
        return MediaLink.read_list(value or [])
    except ValidationError:
        return ()


def _link_lines(raw: str, saved: JSONValue) -> list[JSONValue]:
    """Links typed one per line. A URL already saved keeps its kind; a new one gets a guessed kind.

    A line that is not a web URL is kept, so the form reports it instead of dropping it.
    """
    kinds = {link.url: link.media_type for link in _links(saved)}
    links: list[JSONValue] = []
    for line in dict.fromkeys(line.strip() for line in raw.splitlines() if line.strip()):
        kind = kinds.get(line) or MediaLink.guess(line).media_type
        links.append({"url": line, "kind": kind})
    return links


_MODE_LINE = re.compile(
    r"(-?\d+)[ ,]+(-?\d+)[ ,]+(-?\d+)\s+in\s+(\d+)\s*gt(?:,?\s*push\s+(\d+))?(?:,?\s*pinhole\s+(\d+))?", re.IGNORECASE
)


def _mode_lines(value: JSONValue) -> list[str]:
    """A flying machine's movements as text that `_mode_values` reads back."""
    try:
        modes = FlyingMachineSpec.from_answer(value or []).modes
    except ValidationError:
        return [str(item) for item in value] if isinstance(value, list) else []
    return [
        f"{x} {y} {z} in {mode.cycle_time}gt"
        + (f", push {mode.push_limit}" if mode.push_limit is not None else "")
        + (f", pinhole {mode.pinhole_size}" if mode.pinhole_size is not None else "")
        for mode in modes
        for x, y, z in (mode.displacement,)
    ]


def _mode_values(raw: str) -> list[JSONValue]:
    """Movements typed one per line. A line that is not one is kept, so the form reports it."""
    values: list[JSONValue] = []
    for line in filter(None, map(str.strip, raw.splitlines())):
        if (match := _MODE_LINE.fullmatch(line)) is None:
            values.append(line)
            continue
        x, y, z, cycle, push, pinhole = (None if part is None else int(part) for part in match.groups())
        values.append({"displacement": [x, y, z], "cycle_time": cycle, "push_limit": push, "pinhole_size": pinhole})
    return values
