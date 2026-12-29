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
from squid_ui.interactions.commands import CommandLike
from squid_ui.interactions.ownership import layout_owner
from squid_ui.pages import InitialPage, PageEvent, RoutedPage, page_owner
from squid_ui.paths import Key
from squid_ui.refs import Ref
from squid_ui.target_types import UNSET, RenderTarget, Unset


def item[RenderTargetT = RenderTarget, ContextT = object](
    label: TextLike,
    *children: ChildLike[RenderTargetT, ContextT],
    key: str,
    summary: TextLike | None = None,
    ref: Ref | None = None,
) -> Item[RenderTargetT, ContextT]:
    """Give a browseable entry a label and a body, such as a build name and its details."""
    summary = None if summary is None else Text(summary)
    return Item(key, ItemLabel(Text(label)), _children(children), summary, ref=ref)


def items[RenderTargetT = RenderTarget, ContextT = object](
    *entries: Conditional[Item[RenderTargetT, ContextT]],
    key: Key | None = None,
    opened: str | None = None,
    on_change: CommandLike[OpenEvent[str | None, ContextT]] | None = None,
    display: ItemDisplay = ItemDisplay.AUTO,
    flexibility: Flexibility = Flexibility.NORMAL,
    ref: Ref | None = None,
) -> Items[RenderTargetT, ContextT]:
    """Present entries the reader can open, like a help index with one topic expanded.

    Without ``on_change``, the runtime remembers which entry the reader opened.
    """
    return Items(key, _collect(entries, (Item,)), layout_owner(opened, on_change), display, flexibility, ref=ref)


def field(
    label: TextLike,
    value: TextLike,
    *,
    key: Key | None = None,
    importance: Importance = Importance.NORMAL,
    fallbacks: Iterable[TextLike] = (),
    ref: Ref | None = None,
) -> Field:
    """Show a labelled fact such as “Width: 4 blocks”. Fallbacks give shorter values."""
    return Field(key, label, value, importance, fallbacks, ref=ref)


def fields(*entries: Conditional[Field]) -> Fields:
    """Collect related facts, such as width, depth, and height, into one display."""
    return Fields(_collect(entries, (Field,)))


def bullet(
    content: TextLike,
    *,
    key: Key | None = None,
    importance: Importance = Importance.NORMAL,
    fallbacks: Iterable[TextLike] = (),
    ref: Ref | None = None,
) -> ListItem:
    """One entry of a `bullets` list. Fallbacks give shorter forms of the entry."""
    return ListItem(key, content, importance, fallbacks, ref=ref)


def bullets(
    *entries: Conditional[ListItem | TextLike | Template],
    key: Key | None = None,
    ordered: bool = False,
    page_size: int | Unset | None = UNSET,
    group_size: int | None = None,
    page: int | InitialPage | RoutedPage = 0,
    on_change: Callable[[PageEvent], Awaitable[None]] | None = None,
    split_footer: Callable[[int, int], TextLike] | None = None,
    flows: bool = False,
    markers: bool = True,
    ref: Ref | None = None,
) -> List:
    """Show a bullet list, or set ``ordered=True`` for numbered steps.

    ``page`` is where it opens; with ``on_change`` the application keeps the page.
    With ``flows=True`` the list has no pager and continues in the enclosing region instead.
    ``markers=False`` leaves out the bullets, for lines that need `bullet` fallbacks.
    """
    collected = _collect(entries, (ListItem, str, Text, Template))
    return List(
        tuple(entry if isinstance(entry, ListItem) else bullet(entry) for entry in collected),
        key,
        ordered,
        None if page_size is UNSET else page_size,
        page_owner(page, on_change),
        group_size=group_size,
        split_footer=split_footer,
        flows=flows,
        markers=markers,
        # A maximum page size does not apply to lists with fixed groups or no pager.
        unset=frozenset({"page_size"} if page_size is UNSET and group_size is None and not flows else ()),
        ref=ref,
    )


def column(heading: TextLike, *, key: Key | None = None) -> Column:
    """One column of a `table`."""
    return Column(key, heading)


def columns(*entries: Conditional[Column]) -> Columns:
    """The ordered schema that precedes a `table`'s rows."""
    collected = _collect(entries, (Column,))
    if not collected:
        message = "Provide at least one column"
        raise ValueError(message)
    return Columns(collected)


def table_row(*cells: TextLike, key: Key | None = None, ref: Ref | None = None) -> TableRow:
    """One row of a `table`; cells are positional, in column order."""
    return TableRow(key, cells, ref=ref)


def table(
    columns: Columns,
    *rows: Conditional[TableRow],
    key: Key | None = None,
    display: TableDisplay | Unset = UNSET,
    flexibility: Flexibility = Flexibility.NORMAL,
    ref: Ref | None = None,
) -> Table:
    """Compare rows against the same column labels, such as builds by size and speed."""
    return Table(
        columns,
        _collect(rows, (TableRow,)),
        key,
        TableDisplay.AUTO if display is UNSET else display,
        flexibility,
        unset=frozenset({"display"} if display is UNSET else ()),
        ref=ref,
    )
