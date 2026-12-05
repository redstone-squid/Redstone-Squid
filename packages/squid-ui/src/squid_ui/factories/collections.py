"""Build collections of keyed entries: items, fields, bullets, and table rows."""

from collections.abc import Awaitable, Callable, Iterable
from string.templatelib import Template

from squid_i18n import Text, TextLike
from squid_ui.authoring.adaptations import Importance
from squid_ui.authoring.semantic import (
    Column,
    Columns,
    Field,
    Fields,
    Flexibility,
    Item,
    ItemDisplay,
    ItemLabel,
    Items,
    List,
    ListItem,
    Table,
    TableDisplay,
    TableRow,
)
from squid_ui.factories._inputs import ChildLike, Conditional, _children, _collect
from squid_ui.interactions import OpenEvent
from squid_ui.interactions.ownership import layout_owner
from squid_ui.overflow import PageEvent, RoutedPage, page_owner
from squid_ui.pages import InitialPage
from squid_ui.target_types import RenderTarget


def item[RenderTargetT = RenderTarget, ContextT = object](
    label: TextLike, *children: ChildLike[RenderTargetT, ContextT], key: str, summary: TextLike | None = None
) -> Item[RenderTargetT, ContextT]:
    """Give a browseable entry a label and a body, such as a build name and its details."""
    summary = None if summary is None else Text(summary)
    return Item(key, ItemLabel(Text(label)), _children(children, "sl.item()"), summary)


def items[RenderTargetT = RenderTarget, ContextT = object](
    *entries: Conditional[Item[RenderTargetT, ContextT]],
    key: str,
    opened: str | None = None,
    on_change: Callable[[OpenEvent[str | None, ContextT]], Awaitable[None]] | None = None,
    display: ItemDisplay = ItemDisplay.AUTO,
    flexibility: Flexibility = Flexibility.NORMAL,
) -> Items[RenderTargetT, ContextT]:
    """Present entries the reader can open, like a help index with one topic expanded.

    Without ``on_change``, the runtime remembers which entry the reader opened.
    """
    return Items(
        key,
        _collect(entries, (Item,), "sl.items()"),
        layout_owner(opened, on_change),
        display,
        flexibility,
    )


def field(
    label: TextLike,
    value: TextLike,
    *,
    key: str = "",
    importance: Importance = Importance.NORMAL,
    fallbacks: Iterable[TextLike] = (),
) -> Field:
    """Show a labelled fact such as “Width: 4 blocks”. Fallbacks give shorter values."""
    return Field(key, Text(label), Text(value), importance, tuple(Text(fallback) for fallback in fallbacks))


def fields(*entries: Conditional[Field]) -> Fields:
    """Collect related facts, such as width, depth, and height, into one display."""
    return Fields(_collect(entries, (Field,), "sl.fields()"))


def bullet(
    content: TextLike,
    *,
    key: str = "",
    importance: Importance = Importance.NORMAL,
    fallbacks: Iterable[TextLike] = (),
) -> ListItem:
    """One entry of a `bullets` list. Fallbacks give shorter forms of the entry."""
    return ListItem(key, Text(content), importance, tuple(Text(fallback) for fallback in fallbacks))


def bullets(
    *entries: Conditional[ListItem | TextLike | Template],
    key: str,
    ordered: bool = False,
    page_size: int | None = None,
    group_size: int | None = None,
    page: int | InitialPage | RoutedPage = 0,
    on_change: Callable[[PageEvent], Awaitable[None]] | None = None,
    split_footer: Callable[[int, int], TextLike] | None = None,
    flows: bool = False,
) -> List:
    """Show a bullet list, or set ``ordered=True`` for numbered steps.

    ``page`` is where it opens; with ``on_change`` the application keeps the page.
    With ``flows=True`` the list has no pager and continues in the enclosing region instead.
    """
    collected = _collect(entries, (ListItem, str, Text, Template), "sl.bullets()")
    return List(
        tuple(entry if isinstance(entry, ListItem) else bullet(entry) for entry in collected),
        key,
        ordered,
        page_size,
        page_owner(page, on_change),
        group_size=group_size,
        split_footer=split_footer,
        flows=flows,
    )


def column(heading: TextLike, *, key: str = "") -> Column:
    """One column of a `table`."""
    heading = Text(heading)
    return Column(key, heading)


def columns(*entries: Conditional[Column]) -> Columns:
    """The ordered schema that precedes a `table`'s rows."""
    collected = _collect(entries, (Column,), "sl.columns()")
    if not collected:
        message = "sl.columns() needs at least one column"
        raise ValueError(message)
    return Columns(collected)


def table_row(*cells: TextLike, key: str = "") -> TableRow:
    """One row of a `table`; cells are positional, in column order."""
    cells = tuple(Text(value) for value in cells)
    return TableRow(key, tuple(cells))


def table(
    columns: Columns,
    *rows: Conditional[TableRow],
    key: str,
    display: TableDisplay = TableDisplay.AUTO,
    flexibility: Flexibility = Flexibility.NORMAL,
) -> Table:
    """Compare rows against the same column labels, such as builds by size and speed."""
    return Table(
        columns,
        _collect(rows, (TableRow,), "sl.table()"),
        key,
        display,
        flexibility,
    )
