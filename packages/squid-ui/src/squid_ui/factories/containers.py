"""Group semantic children and define disclosure and pagination boundaries."""

from collections.abc import Awaitable, Callable, Sequence
from typing import TYPE_CHECKING

from squid_i18n import Text, TextLike
from squid_ui.authoring.semantic import (
    Article,
    Aside,
    Boundary,
    Cluster,
    Contextual,
    Details,
    Document,
    DocumentLike,
    Heading,
    Paginated,
    Section,
    Stack,
    Summary,
    Themed,
    Tone,
)
from squid_ui.authoring.traversal import namespace_keys
from squid_ui.factories._inputs import ChildLike, _children
from squid_ui.interactions import OpenEvent
from squid_ui.interactions.commands import CommandLike
from squid_ui.interactions.ownership import layout_owner
from squid_ui.pages import InitialPage, PageEvent, RoutedPage, page_owner
from squid_ui.palette import INHERIT, Accent, Palette, Role
from squid_ui.refs import Ref
from squid_ui.target_types import UNSET, RenderTarget, Unset

if TYPE_CHECKING:
    from squid_ui.layout import LayoutContext


def stack[RenderTargetT = RenderTarget, ContextT = object](
    *children: ChildLike[RenderTargetT, ContextT],
    key: str | None = None,
    ref: Ref | None = None,
) -> Stack[RenderTargetT, ContextT]:
    """Put children in reading order, such as a warning above a row of actions."""
    return Stack(_children(children), key=key, ref=ref)


def cluster[RenderTargetT = RenderTarget, ContextT = object](
    *children: ChildLike[RenderTargetT, ContextT],
    key: str | None = None,
    scope: str | None = None,
    ref: Ref | None = None,
) -> Cluster[RenderTargetT, ContextT]:
    """Show related peers, such as tags, that can sit side by side or wrap.

    For repeated rows, scope supplies the cluster key and prefixes its authored controls'
    local keys. For example, scope="credits" turns an Edit button's key into "credits.edit".
    """
    nodes = _children(children)
    if scope is None:
        return Cluster(nodes, key=key, ref=ref)
    if not scope or key is not None:
        message = "a cluster scope must be nonempty and supplies the cluster's key"
        raise ValueError(message)
    return Cluster(namespace_keys(nodes, scope), key=scope, ref=ref)


def themed[RenderTargetT = RenderTarget, ContextT = object](
    palette: Palette, *children: ChildLike[RenderTargetT, ContextT]
) -> Themed[RenderTargetT, ContextT]:
    """Apply a presentation palette to one semantic subtree."""
    return Themed(_children(children), palette)


def section[RenderTargetT = RenderTarget, ContextT = object](
    *children: ChildLike[RenderTargetT, ContextT],
    title: TextLike | Heading | None = None,
    accent: Accent = INHERIT,
    thumbnail: str | None = None,
    key: str | None = None,
    footer: Sequence[ChildLike[RenderTargetT, ContextT]] = (),
    ref: Ref | None = None,
) -> Section[RenderTargetT, ContextT]:
    """Group related content, such as a build's measurements and description.

    Discord V2 puts a top-level section in a frame. Nested sections share that
    frame and keep their titles. A thumbnail goes beside the title. ``footer`` closes
    the section, and repeats on every page when the section is split.
    """
    if thumbnail is not None and title is None:
        message = "a section thumbnail needs a title"
        raise ValueError(message)
    heading = title if isinstance(title, Heading) else Heading(Text(title)) if title is not None else None
    return Section(
        heading,
        _children(children),
        accent,
        thumbnail,
        key,
        footer=_children(tuple(footer), parameter="footer"),
        ref=ref,
    )


def article[RenderTargetT = RenderTarget, ContextT = object](
    heading: Heading,
    *children: ChildLike[RenderTargetT, ContextT],
    accent: Accent = INHERIT,
    thumbnail: str | None = None,
) -> Article[RenderTargetT, ContextT]:
    """Present standalone content, such as a release announcement with its own heading."""
    return Article(heading, _children(children), accent, thumbnail)


def aside[RenderTargetT = RenderTarget, ContextT = object](
    *children: ChildLike[RenderTargetT, ContextT], tone: Tone | Role = Tone.NEUTRAL
) -> Aside[RenderTargetT, ContextT]:
    """Set supporting text apart, such as a tip beside the main instructions."""
    return Aside(_children(children), tone)


def details[RenderTargetT = RenderTarget, ContextT = object](
    label: TextLike,
    *children: ChildLike[RenderTargetT, ContextT],
    key: str,
    open: bool = False,
    on_change: CommandLike[OpenEvent[bool, ContextT]] | None = None,
    ref: Ref | None = None,
) -> Details[RenderTargetT, ContextT]:
    """Give readers an expandable label such as “Show wiring notes”.

    Without ``on_change``, the runtime remembers whether the reader opened it.
    """
    return Details(key, Summary(Text(label)), _children(children), layout_owner(open, on_change), ref=ref)


def paginated[RenderTargetT = RenderTarget, ContextT = object](
    *children: ChildLike[RenderTargetT, ContextT],
    key: str,
    title: TextLike | None = None,
    header: Sequence[ChildLike[RenderTargetT, ContextT]] = (),
    footer: Sequence[ChildLike[RenderTargetT, ContextT]] = (),
    page: int | InitialPage | RoutedPage = 0,
    on_change: Callable[[PageEvent], Awaitable[None]] | None = None,
    page_size: int | Unset | None = UNSET,
    ref: Ref | None = None,
) -> Paginated[RenderTargetT, ContextT]:
    """Show one page of content below a fixed header and above a fixed footer.

    Use this for a results list whose filters and actions stay in place as the
    reader presses Next. The target fits what it can, up to ``page_size`` units.

    ``page`` is where it opens; with ``on_change`` the application keeps the page.
    """
    title = Text(title) if title is not None else Text("")
    return Paginated(
        _children(children),
        key,
        title,
        _children(tuple(header), parameter="header"),
        _children(tuple(footer), parameter="footer"),
        page_owner(page, on_change),
        None if page_size is UNSET else page_size,
        unset=frozenset({"page_size"} if page_size is UNSET else ()),
        ref=ref,
    )


def context[R, C](
    callback: Callable[[LayoutContext], DocumentLike[R, C]],
    *,
    key: str,
    initial: DocumentLike[R, C] = (),
    components: tuple[Boundary[R, C], ...] = (),
) -> Contextual[R, C]:
    """Build content from layout facts using a callback that runs without side effects."""
    if not key:
        message = "a contextual occurrence requires a nonempty key"
        raise ValueError(message)
    document = Document.of(initial)
    if document.assets or document.key is not None:
        message = "context initial content cannot declare document assets or identity"
        raise ValueError(message)
    return Contextual(document.children, key, callback=callback, components=components)
