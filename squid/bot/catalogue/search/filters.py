"""Edit a search query through filter rows, a field list and a sort panel.

Pick one field or several, then enter each value through a picker, menu, or form.
A batch of fields applies after the last value is entered.
"""

from collections.abc import Awaitable, Callable, Mapping
from difflib import SequenceMatcher
from functools import partial
from typing import Any, override
from uuid import uuid4

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.app import RedstoneSquid
from squid.bot.catalogue.search.clauses import CatalogueQuery
from squid.bot.catalogue.search.labels import filter_label
from squid.bot.lookup import suggestion_picker
from squid.bot.routes import AppNode, AppRequest
from squid.bot.ui import tr
from squid.core.search.application.fields import FieldRegistry
from squid.core.search.application.parser import QuerySyntaxError, SearchQueryParser
from squid.core.search.domain import SearchMode
from squid.core.search.domain.fields import FieldDefinition, FieldType
from squid.core.search.domain.query import (
    BooleanExpression,
    BooleanOperator,
    ComparisonOperator,
    FieldExpression,
    NotExpression,
    PresenceExpression,
    QueryExpression,
    TextExpression,
    combine_clauses,
    query_leaves,
    replace_clause,
)
from squid.core.search.domain.scope import SearchScope
from squid.core.suggestions.domain import Suggestion
from squid_ui.ext.discord import ActionEvent, PressEvent, SubmitEvent
from squid_ui.ext.discord.target_types import ComponentsV2Target

# Suggestion sources for fields whose values are names from a catalogue.
VALUE_SOURCES = {
    "creator": "creators",
    "restriction": "approved_restrictions",
    "pattern": "approved_patterns",
    "tag": "approved_showcase_tags",
    "version": "approved_source_versions",
}

# Filter rows shown per page; long queries page through them.
_CLAUSES_PER_PAGE = 5
_PICKER_PAGE_SIZE = 10


class CatalogueSearch(ui.Reactive):
    """The search shown in the catalogue summary and its open filter panel."""

    query: CatalogueQuery = ui.state()
    sort: str = ui.state("")
    mode: SearchMode = ui.state(SearchMode.LEXICAL)
    creators: Mapping[str, str] = ui.state(factory=dict, opaque=True)
    filters: Mapping[str, tuple[tuple[int, ...], QueryExpression]] = ui.state(factory=dict, opaque=True)
    """Each filter in the query and its place there, under an ID that it keeps when the query changes around it."""

    def __init__(self, query: CatalogueQuery) -> None:
        self._set_query(query)

    def apply(self, query: CatalogueQuery, sort: str, creators: Mapping[str, str] | None = None) -> None:
        self._set_query(query)
        self.sort = sort
        self.creators = creators or {}

    def _set_query(self, query: CatalogueQuery) -> None:
        self.query = query
        expression = query.parsed.expression
        leaves = query_leaves(expression) if expression is not None else ()
        ids: list[str] = []
        changes = SequenceMatcher(None, [item for _, item in self.filters.values()], [item for _, item in leaves])
        for _, old_start, old_end, start, end in changes.get_opcodes():
            kept = list(self.filters)[old_start:old_end][: end - start]
            ids += (*kept, *(uuid4().hex for _ in range(end - start - len(kept))))
        self.filters = dict(zip(ids, leaves, strict=True))


class GuidedSearch(ui.Component[ComponentsV2Target, AppRequest]):
    """Filter and sort controls for a catalogue search. Call `start` before showing it."""

    field_picker: widgets.SearchPicker[Suggestion, AppRequest] | None = ui.state(None, opaque=True)
    value_picker: widgets.SearchPicker[Suggestion, AppRequest] | None = ui.state(None, opaque=True)
    """The named values of `selected`, for fields whose values come from the catalogue."""
    selected: FieldDefinition | None = ui.state(None)
    """The field whose value is being chosen; `None` shows the field list."""
    pending_fields: tuple[FieldDefinition, ...] = ui.state(())
    pending_clauses: tuple[QueryExpression, ...] = ui.state(())
    sort_picker: widgets.SearchPicker[Suggestion, AppRequest] | None = ui.state(None, opaque=True)
    filters = ui.ref()

    def __init__(
        self,
        search: CatalogueSearch,
        *,
        parser: SearchQueryParser,
        on_apply: Callable[[CatalogueQuery, str], Awaitable[None]],
        actions: Callable[[], tuple[ui.semantic.Action[AppRequest], ...]] | None = None,
    ) -> None:
        self.search = search
        self.scope = parser.scope
        self.on_apply = on_apply
        self.actions = actions
        self.parser = parser

    async def start(self, event: ActionEvent[RedstoneSquid]) -> None:
        """Load the field list, which stays open below the filters."""
        self.field_picker = await suggestion_picker(
            event,
            "search_fields",
            self._fields_picked,
            key="filter-lookup",
            retain=False,
            page_size=_PICKER_PAGE_SIZE,
            label=lambda item: self.parser.registry.display_name(item.value),
            search_label=tr(t"guided-search-search-filter = Search fields"),
            placeholder=tr(t"guided-search-field-placeholder = Choose fields to filter by"),
            context={"scope": self.scope},
            maximum=_PICKER_PAGE_SIZE,
            listed=True,
        )

    async def _apply_expression(self, expression: QueryExpression | None) -> None:
        await self.on_apply(self.search.query.with_expression(self.parser, expression), self.search.sort)

    async def _replace(self, filter_id: str, replacement: QueryExpression | None) -> None:
        expression = self.search.query.parsed.expression
        assert expression is not None
        path, _ = self.search.filters[filter_id]
        await self._apply_expression(replace_clause(expression, path, replacement))

    @override
    def render(self) -> tuple[AppNode, ...]:
        nodes: list[AppNode] = [self._controls()]
        root = self.search.query.parsed.expression
        if isinstance(root, BooleanExpression | NotExpression):
            nodes.append(ui.paragraph(self.search.query.parsed.normalized))
        if self.search.filters:
            nodes.append(
                ui.paginated(
                    *(self._clause_row(filter_id).unbreakable() for filter_id in self.search.filters),
                    key="clauses",
                    title="",
                    page_size=_CLAUSES_PER_PAGE,
                    ref=self.filters,
                )
            )
        nodes.extend(self._filter_panel())
        if self.sort_picker is not None:
            nodes.extend((ui.heading(tr(t"guided-search-sort = Sort by")), self.sort_picker))
        return tuple(nodes)

    def _controls(self) -> AppNode:
        return ui.actions(
            ui.form_trigger(
                tr(t"guided-search-edit-query = Type a query"),
                self._query_form(self.search.query.text),
                key="advanced",
                on_submit=self._advanced,
            ),
            ui.action(
                tr(t"guided-search-sorting = Sort"),
                self._toggle_sort,
                key="sort",
                tone=ui.Tone.SUCCESS if self.sort_picker is not None else ui.Tone.NEUTRAL,
            ),
            *(self.actions() if self.actions is not None else ()),
            key="search-controls",
            overflow=ui.semantic.ControlOverflow.WRAP,
        )

    def _filter_panel(self) -> tuple[AppNode, ...]:
        field = self.selected
        if field is None:
            if self.field_picker is None:
                return ()
            return (ui.heading(tr(t"guided-search-add-filter = Add filter")), self.field_picker)
        name = field.display_name
        step = len(self.pending_clauses) + 1
        total = step + len(self.pending_fields)
        heading = ui.heading(
            tr(t"guided-search-filter-progress = Filter by {name} ({step} of {total})")
            if total > 1
            else tr(t"guided-search-filter-heading = Filter by {name}")
        )
        change = ui.action(
            tr(t"guided-search-cancel-batch = Cancel adding filters")
            if total > 1
            else tr(t"guided-search-change-field = Choose another field"),
            self._change_field,
            key="change-field",
        )
        presence = ui.form_trigger(
            tr(t"guided-search-check-presence = Check presence"),
            self._presence_form(field),
            key=f"{field.name}.presence",
            on_submit=partial(self._add_presence, field),
        )
        if self.value_picker is not None:
            return (heading, self.value_picker, ui.actions(presence, change, key="filter-step", overflow="menu"))
        values = _menu_values(field, self.scope)
        if values:
            return (
                heading,
                ui.choices(
                    *(ui.choice(label, key=value) for value, label in values),
                    key=f"{field.name}.value-choice",
                    maximum=len(values),
                    on_change=partial(self._choose_menu_value, field),
                    placeholder=tr(t"guided-search-value-placeholder = Choose {name}"),
                ),
                ui.actions(presence, change, key="filter-step", overflow="menu"),
            )
        return (
            heading,
            ui.actions(
                ui.form_trigger(
                    tr(t"guided-search-selected-field = Set {name} filter"),
                    self._field_form(field),
                    key=f"{field.name}.value",
                    on_submit=partial(self._add, field),
                ),
                presence,
                change,
                key="filter-step",
                overflow=ui.semantic.ControlOverflow.WRAP,
            ),
        )

    def _clause_row(self, filter_id: str) -> ui.semantic.Actions[AppRequest]:
        path, item = self.search.filters[filter_id]
        operand = item.operand if isinstance(item, NotExpression) else item
        negated = isinstance(item, NotExpression)
        if isinstance(operand, PresenceExpression):
            form = self._presence_form(operand.field, is_set=operand.is_set != negated)
        elif isinstance(operand, FieldExpression):
            form = self._field_form(operand.field, operand, negated=negated)
        else:
            form = self._text_form(operand, negated=negated)
        root = self.search.query.parsed.expression
        assert root is not None
        parent = root
        for step in path[:-1]:
            if isinstance(parent, NotExpression):
                parent = parent.operand
            else:
                assert isinstance(parent, BooleanExpression)
                parent = parent.operands[step]
        switch = []
        if path and isinstance(parent, BooleanExpression):
            replacement = parent.switched_selection(path[-1])
            if replacement is not None:
                switch.append(
                    ui.action(
                        tr(t"guided-search-use-all = Match all of these values")
                        if parent.operator is BooleanOperator.OR
                        else tr(t"guided-search-use-any = Match any of these values"),
                        partial(self._switch_selection, path[:-1], replacement),
                        key=f"switch-{filter_id}",
                    )
                )
        return ui.actions(
            ui.form_trigger(
                filter_label(item, self.search.creators),
                form,
                key=f"edit-{filter_id}",
                on_submit=partial(self._edit_clause, filter_id),
            ),
            ui.action(
                tr(t"guided-search-remove-clause = Remove"),
                partial(self._remove, filter_id),
                key=f"remove-{filter_id}",
            ),
            *switch,
            key=f"filter-{filter_id}",
            overflow=ui.semantic.ControlOverflow.WRAP,
        )

    async def _switch_selection(
        self, path: tuple[int, ...], replacement: QueryExpression, _event: PressEvent[RedstoneSquid]
    ) -> None:
        root = self.search.query.parsed.expression
        assert root is not None
        await self._apply_expression(replace_clause(root, path, replacement))

    def _query_form(self, query: str) -> ui.forms.FormSpec[AppRequest]:
        return ui.forms.FormSpec[AppRequest](
            tr(t"guided-search-query-title = Search query"),
            (
                ui.forms.TextField(
                    key="query",
                    label=tr(t"guided-search-query-label = Words and filters, e.g. door width<=5"),
                    default=query,
                    required=False,
                    maximum=1000,
                    strip=False,
                ),
            ),
        )

    async def _advanced(self, event: SubmitEvent[RedstoneSquid]) -> None:
        query = CatalogueQuery.from_text(self.parser, str(event.values.get("query") or ""))
        self._close_field()
        await self.on_apply(query, self.search.sort)
        self._reveal_filter(0, event)

    def _field_form(
        self,
        field: FieldDefinition,
        existing: FieldExpression | None = None,
        *,
        negated: bool = False,
    ) -> ui.forms.FormSpec[AppRequest]:
        """Build the form that adds or edits a filter on `field`, prefilled from `existing`."""
        label = field.display_name
        value = existing.value if existing is not None else None
        default = FieldRegistry.written(existing) if existing is not None else ""
        fields: list[ui.forms.FormField[Any, Any]] = []
        choices = field.choices(self.scope)
        if choices and (not default or default in choices):
            fields.append(
                ui.forms.ChoiceField(
                    key="value",
                    label=label,
                    default=default or None,
                    options=tuple(
                        ui.forms.ChoiceOption(item, item.replace("_", " ").capitalize(), item) for item in choices
                    ),
                )
            )
        elif field.value_type is FieldType.BOOLEAN:
            fields.append(ui.forms.BoolField(key="value", label=label, default=value is True))
        else:
            fields.append(
                ui.forms.TextField(
                    key="value",
                    label=label,
                    default=default,
                    maximum=200,
                    placeholder=tr(t"guided-search-range-placeholder = 5, <=5, >=3 or 3..7")
                    if field.supports_range
                    else None,
                )
            )
        fields.append(
            ui.forms.BoolField(
                key="negated",
                label=tr(t"guided-search-negated = Exclude matches"),
                default=negated,
            )
        )
        return ui.forms.FormSpec[AppRequest](label, tuple(fields))

    def _presence_form(self, field: FieldDefinition, *, is_set: bool = True) -> ui.forms.FormSpec[AppRequest]:
        return ui.forms.FormSpec[AppRequest](
            field.display_name,
            (
                ui.forms.ChoiceField(
                    key="presence",
                    label=tr(t"guided-search-field-presence = Field presence"),
                    default="set" if is_set else "missing",
                    options=(
                        ui.forms.ChoiceOption("set", tr(t"guided-search-is-set = Is set"), "set"),
                        ui.forms.ChoiceOption("missing", tr(t"guided-search-is-not-set = Is not set"), "missing"),
                    ),
                ),
            ),
        )

    def _text_form(self, item: QueryExpression, *, negated: bool = False) -> ui.forms.FormSpec[AppRequest]:
        assert isinstance(item, TextExpression)
        return ui.forms.FormSpec[AppRequest](
            tr(t"guided-search-edit-text = Edit keywords"),
            (
                ui.forms.TextField(
                    key="value", label=tr(t"guided-search-keywords = Keywords"), default=item.value, maximum=500
                ),
                ui.forms.BoolField(
                    key="negated", label=tr(t"guided-search-negated = Exclude matches"), default=negated
                ),
            ),
        )

    def _field_expression(self, field: FieldDefinition, event: SubmitEvent[RedstoneSquid]) -> FieldExpression:
        return FieldRegistry.comparison(field, str(event.values["value"]), scope=self.scope)

    async def _edit_clause(self, filter_id: str, event: SubmitEvent[RedstoneSquid]) -> None:
        _, item = self.search.filters[filter_id]
        item = item.operand if isinstance(item, NotExpression) else item
        if isinstance(item, PresenceExpression):
            replacement = PresenceExpression(item.field, is_set=event.values["presence"] == "set")
        elif isinstance(item, FieldExpression):
            replacement = self._field_expression(item.field, event)
        else:
            assert isinstance(item, TextExpression)
            replacement = self._keywords(str(event.values["value"]), phrase=item.phrase)
        await self._replace(filter_id, NotExpression(replacement) if event.values.get("negated") else replacement)

    def _keywords(self, value: str, *, phrase: bool) -> TextExpression:
        """Keep loose words loose. Quote text that the query syntax would read as something else."""
        words = TextExpression(" ".join(value.split()))
        try:
            loose = not phrase and self.parser.parse(words.value).expression == words
        except QuerySyntaxError:
            loose = False
        return words if loose else TextExpression(value, phrase=True)

    def close_panels(self) -> None:
        self._close_field()
        self.sort_picker = None

    async def _toggle_sort(self, event: PressEvent[RedstoneSquid]) -> None:
        if self.sort_picker is not None:
            self.sort_picker = None
            return
        self.sort_picker = await suggestion_picker(
            event,
            "search_sorts",
            self._sort_picked,
            key="sort-lookup",
            retain=False,
            page_size=_PICKER_PAGE_SIZE,
            label=lambda item: self.parser.registry.sort_label(item.value),
            search_label=tr(t"guided-search-search-options = Search sort orders"),
            placeholder=tr(t"guided-search-sort-placeholder = Choose a sort order"),
            context={"scope": self.scope},
            listed=True,
        )

    async def _fields_picked(self, event: ui.ActionEvent[AppRequest], items: tuple[Suggestion, ...]) -> None:
        fields = tuple(field for item in items if (field := self.parser.registry.resolve(item.value)) is not None)
        match fields:
            case (field,) if field.name not in VALUE_SOURCES and not _menu_values(field, self.scope):
                # Discord opens a form only as the reply to this pick. The field list stays on
                # screen, because the form's handler belongs to it.
                await event.present_form(
                    self._field_form(field), key=f"{field.name}.value", on_submit=partial(self._add, field)
                )
            case (field, *pending):
                await self._open_field(event, field)
                self.pending_fields = tuple(pending)

    async def _open_field(self, event: ActionEvent[RedstoneSquid], field: FieldDefinition) -> None:
        picker = None
        if field.name in VALUE_SOURCES:

            async def chosen(action: ui.ActionEvent[AppRequest], values: tuple[Suggestion, ...]) -> None:
                if values:
                    await self._add_choices(field, tuple(value.value for value in values), action)

            name = field.display_name
            picker = await suggestion_picker(
                event,
                VALUE_SOURCES[field.name],
                chosen,
                key="value-lookup",
                retain=False,
                page_size=_PICKER_PAGE_SIZE,
                maximum=_PICKER_PAGE_SIZE,
                search_label=tr(t"guided-search-search-values = Search {name}"),
                placeholder=tr(t"guided-search-value-placeholder = Choose {name}"),
                listed=True,
            )
        self.value_picker = picker
        self.selected = field

    async def _change_field(self, _event: ActionEvent[RedstoneSquid]) -> None:
        self._close_field()

    def _close_field(self) -> None:
        """Discard the chosen field and any batch, and show the field list again."""
        self.value_picker = None
        self.selected = None
        self.pending_fields = ()
        self.pending_clauses = ()

    async def _choose_menu_value(self, field: FieldDefinition, event: ui.ChoiceEvent[AppRequest]) -> None:
        await self._add_choices(field, tuple(event.selected), event)

    async def _add_choices(
        self, field: FieldDefinition, values: tuple[str, ...], event: ui.ActionEvent[AppRequest]
    ) -> None:
        clauses = []
        for raw in values:
            value = FieldRegistry.coerce(field, raw, scope=self.scope)
            clauses.append(FieldExpression(field, ComparisonOperator.EQUAL, value, phrase=isinstance(value, str)))
        group = combine_clauses(BooleanOperator.OR, *clauses)
        if group is not None:
            await self._apply_filter(field, group, event)

    async def _sort_picked(self, _event: ui.ActionEvent[AppRequest], items: tuple[Suggestion, ...]) -> None:
        if items and items[0].value != self.search.sort:
            await self.on_apply(self.search.query, items[0].value)

    async def _add(self, field: FieldDefinition, event: SubmitEvent[RedstoneSquid]) -> None:
        value = self._field_expression(field, event)
        addition = NotExpression(value) if event.values.get("negated") else value
        if self.selected is None:
            # The form opened straight from the field list.
            await self._append((addition,), event)
        else:
            await self._apply_filter(field, addition, event)

    async def _add_presence(self, field: FieldDefinition, event: SubmitEvent[RedstoneSquid]) -> None:
        await self._apply_filter(field, PresenceExpression(field, is_set=event.values["presence"] == "set"), event)

    async def _apply_filter(
        self, field: FieldDefinition, addition: QueryExpression, event: ui.ActionEvent[AppRequest]
    ) -> None:
        if self.selected != field:
            return
        additions = (*self.pending_clauses, addition)
        if self.pending_fields:
            next_field, *remaining = self.pending_fields
            await self._open_field(event, next_field)
            self.pending_fields = tuple(remaining)
            self.pending_clauses = additions
            return
        self._close_field()
        await self._append(additions, event)

    async def _append(self, additions: tuple[QueryExpression, ...], event: ui.ActionEvent[AppRequest]) -> None:
        expression = self.search.query.parsed.expression
        clauses = additions if expression is None else (expression, *additions)
        await self._apply_expression(combine_clauses(BooleanOperator.AND, *clauses))
        self._reveal_filter(-len(query_leaves(additions[-1])), event)

    def _reveal_filter(self, position: int, event: ui.ActionEvent[AppRequest]) -> None:
        if self.search.filters:
            event.reveal(self.filters, f"filter-{list(self.search.filters)[position]}")

    async def _remove(self, filter_id: str, _event: PressEvent[RedstoneSquid]) -> None:
        await self._replace(filter_id, None)


def _menu_values(field: FieldDefinition, scope: SearchScope) -> tuple[tuple[str, ui.TextLike], ...]:
    """Return (value, label) pairs for a field chosen from a short menu, or nothing for other fields."""
    if field.value_type is FieldType.BOOLEAN:
        return (("true", tr(t"guided-search-yes = Yes")), ("false", tr(t"guided-search-no = No")))
    if choices := field.choices(scope):
        return tuple((item, item.replace("_", " ").capitalize()) for item in choices)
    return ()
