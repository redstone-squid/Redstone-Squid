"""Browse a core listing that returns `Page` results."""

from collections.abc import Awaitable, Callable

import squid_ui as ui
from squid.core.pagination import FIRST_PAGE, Page, PageAnchor, PageCursor, PageSelector

type PageListing[ItemT] = Callable[[PageSelector, int], Awaitable[Page[ItemT]]]

_OFFSET = "offset:"


class PageSource[ItemT]:
    """Follow a listing's own neighbour addresses, as `widgets.BrowseSession` asks.

    Rows can leave a list between presses. When the requested page comes back empty but
    the list is not, the source starts again from the first page.
    """

    capabilities = ui.sources.SourceCapabilities(backward=True)

    def __init__(self, listing: PageListing[ItemT]) -> None:
        self._listing = listing

    async def fetch(self, position: ui.sources.Position, fetch_size: int) -> ui.sources.Batch[ItemT]:
        anchor = position.anchor
        page = await self._listing(_selector(anchor), fetch_size)
        if anchor is not None and not page.items and page.total:
            anchor, page = None, await self._listing(FIRST_PAGE, fetch_size)
        return page_batch(page, anchor)


def page_batch[ItemT](page: Page[ItemT], anchor: str | None = None) -> ui.sources.Batch[ItemT]:
    """A fetched page as a batch, such as the first page a screen read to decide whether to open."""
    return ui.sources.Batch(
        ui.sources.Position(anchor), page.items, previous=_position(page.prev), next=_position(page.next)
    )


def _selector(anchor: str | None) -> PageSelector:
    if anchor is None:
        return FIRST_PAGE
    if anchor.startswith(_OFFSET):
        return PageSelector(offset=int(anchor.removeprefix(_OFFSET)))
    return PageSelector(cursor=PageCursor.decode(anchor))


def _position(anchor: PageAnchor | None) -> ui.sources.Position | None:
    if anchor is None:
        return None
    if anchor.cursor is not None:
        return ui.sources.Position(anchor.cursor.encode())
    return ui.sources.Position(f"{_OFFSET}{anchor.offset}")
