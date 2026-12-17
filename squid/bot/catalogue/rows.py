"""Compact rows for catalogue lists and search results.

Every row has a bold title line, then small, indented detail lines. A search result is
the same row as its catalogue entry, with the matched words underlined.
"""

import squid_ui as ui
from squid_i18n import Text

# The zero-width space preserves the visible indent through Markdown whitespace normalization.
_DETAIL_INDENT = Text("\u200b\u3000")

RECORD_MARKER = "🏆"
"""Marks a build that holds a record, after its title and on its picker option."""

type Dimensions = tuple[int | None, int | None, int | None]


def catalogue_row(title: ui.TextLike, *details: ui.TextLike | None) -> Text:
    """Put a bold title above one small line per detail, leaving out missing details."""
    return _row(ui.strong(title), details)


def build_row(
    build_id: int | str,
    title: ui.TextLike,
    *,
    subtitle: ui.TextLike | None = None,
    dimensions: Dimensions = (None, None, None),
    holds_record: bool = False,
    note: ui.TextLike | None = None,
) -> Text:
    """Show the build ID, its title and 🏆 if it holds a record, then its subtitle and size."""
    build_id = str(build_id)  # An ID is not a quantity; keep locale digit grouping out of it.
    heading = Text(t"#{build_id} ") + ui.strong(title) + (" " + RECORD_MARKER if holds_record else "")
    size = (
        None
        if all(value is None for value in dimensions)
        else " x ".join(str(value) if value is not None else "?" for value in dimensions)
    )
    facts = [fact for fact in (subtitle, size) if fact]
    return _row(heading, (Text.join(" · ", facts) if facts else None, note))


def _row(heading: Text, details: tuple[ui.TextLike | None, ...]) -> Text:
    lines = [_DETAIL_INDENT + detail for detail in details if detail]
    return Text.join("\n", (heading, ui.subtext(Text.join("\n", lines)))) if lines else heading
