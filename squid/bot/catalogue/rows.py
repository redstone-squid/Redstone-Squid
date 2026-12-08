"""Compact rows for catalogue lists and search results.

Rows are plain text so that bold stays free for search highlighting: a search result
is the same row as its catalogue entry, with the matched words in bold.
"""

import squid_ui as sl
from squid_i18n import Text

# The zero-width space preserves the visible indent through Markdown whitespace normalization.
DETAIL_INDENT = Text("\u200b\u3000")

type Dimensions = tuple[int | None, int | None, int | None]


def catalogue_row(title: sl.TextLike, detail: sl.TextLike) -> Text:
    """Put metadata on an indented line below the title."""
    return Text.join("\n", (title, DETAIL_INDENT + detail))


def build_row(build_id: int | str, title: sl.TextLike, dimensions: Dimensions) -> Text:
    """Show the build ID and title, followed by any known dimensions."""
    build_id = str(build_id)  # An ID is not a quantity; keep locale digit grouping out of it.
    heading = Text(t"#{build_id} {title}")
    if all(value is None for value in dimensions):
        return heading
    size = " x ".join(str(value) if value is not None else "?" for value in dimensions)
    return catalogue_row(heading, size)
