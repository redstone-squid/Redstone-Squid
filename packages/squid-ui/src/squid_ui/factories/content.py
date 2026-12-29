"""Build text, status, time, and media content."""

from datetime import datetime

from squid_i18n import Text, TextLike
from squid_ui.authoring.adaptations import Importance
from squid_ui.authoring.semantic import (
    Code,
    Divider,
    Emphasis,
    Figure,
    Flexibility,
    Heading,
    Lines,
    Media,
    MediaDisplay,
    MediaItem,
    Metric,
    Note,
    Paragraph,
    ProgressBar,
    Quote,
    Status,
    Timestamp,
    TimeStyle,
    Tone,
    ZonedTimestamp,
)
from squid_ui.content.assets import FileInput, file
from squid_ui.content.temporal import ZonedDateTime
from squid_ui.factories._inputs import Conditional
from squid_ui.palette import Role
from squid_ui.paths import Key
from squid_ui.refs import Ref


def heading(content: TextLike, *, level: int = 2, importance: Importance = Importance.HIGH) -> Heading:
    """Start a new topic with a heading, such as “Build details”."""
    content = Text(content)
    return Heading(content, level, importance)


def paragraph(
    content: TextLike, *, importance: Importance = Importance.NORMAL, key: Key | None = None, ref: Ref | None = None
) -> Paragraph:
    """Show prose on its own line or block, such as a short build description."""
    content = Text(content)
    return Paragraph(content, importance, key, ref=ref)


def status(content: TextLike, *, tone: Tone | Role = Tone.NEUTRAL, emphasis: Emphasis = Emphasis.NORMAL) -> Status:
    """Show a short outcome such as “Draft saved” or “Review required”."""
    content = Text(content)
    return Status(content, tone, emphasis)


def divider() -> Divider:
    """Separate groups of content."""
    return Divider()


def note(content: TextLike, *, importance: Importance = Importance.LOW) -> Note:
    """Add a quieter line of supporting text, such as “Only you can see this draft”."""
    content = Text(content)
    return Note(content, importance)


def code(content: TextLike, *, language: str = "", importance: Importance = Importance.NORMAL) -> Code:
    """Show code or command output with spacing and line breaks preserved.

    `ui.colored` parts replace the syntax highlighting that Discord would add for `language`.
    """
    return Code(Text(content), language, importance)


def lines(*entries: TextLike | Paragraph, separator: str = "\n") -> Lines:
    """Show unbulleted entries, allowing page breaks between them."""
    return Lines(tuple(entry if isinstance(entry, Paragraph) else paragraph(entry) for entry in entries), separator)


def quote(content: TextLike, *, attribution: TextLike | None = None) -> Quote:
    """Set a quotation apart and optionally name its source."""
    content = Text(content)
    attribution = None if attribution is None else Text(attribution)
    return Quote(content, attribution)


def progress(value: float, *, label: TextLike | None = None, maximum: float = 1.0) -> ProgressBar:
    """Show progress toward a known total, such as 3 of 10 uploaded files."""
    label = None if label is None else Text(label)
    return ProgressBar(value, label, maximum)


def metric(value: int | float | str, label: TextLike, *, unit: str | None = None) -> Metric:
    """Present one prominent measurement, such as “Opening time: 12 ticks”."""
    label = Text(label)
    return Metric(value, label, unit)


def timestamp(
    instant: datetime,
    *,
    style: TimeStyle = TimeStyle.SHORT_DATETIME,
    label: TextLike | None = None,
) -> Timestamp:
    """Show a timezone-aware instant in the target's time format."""
    label = None if label is None else Text(label)
    if instant.tzinfo is None or instant.utcoffset() is None:
        message = "instant must be a timezone-aware datetime"
        raise ValueError(message)
    return Timestamp(instant, style, label)


def zoned_timestamp(value: ZonedDateTime, *, label: TextLike | None = None) -> ZonedTimestamp:
    """An exact instant displayed with its IANA timezone identity."""
    label = None if label is None else Text(label)
    return ZonedTimestamp(value, label)


def figure(
    source: MediaItem | FileInput,
    *,
    caption: TextLike | None = None,
    filename: str | None = None,
    media_type: str | None = None,
) -> Figure:
    """Show a single image or attachment with a caption beneath it."""
    caption = None if caption is None else Text(caption)
    if isinstance(source, MediaItem) and (filename is not None or media_type is not None):
        message = "figure file metadata belongs on its media_item()"
        raise ValueError(message)
    resolved = source if isinstance(source, MediaItem) else media_item(source, filename=filename, media_type=media_type)
    return Figure(resolved, caption)


def media_item(
    source: FileInput,
    *,
    key: Key | None = None,
    filename: str | None = None,
    media_type: str | None = None,
    description: TextLike | None = None,
    spoiler: bool = False,
) -> MediaItem:
    """Describe one gallery entry. Use this for per-item metadata in a gallery."""
    description = None if description is None else Text(description)
    if isinstance(source, str) and filename is None and media_type is None:
        return MediaItem(key, source, description, spoiler)
    asset = file(source, filename=filename, media_type=media_type)
    return MediaItem(key, asset, description, spoiler)


def media(
    *sources: Conditional[MediaItem | FileInput],
    key: Key | None = None,
    filename: str | None = None,
    media_type: str | None = None,
    description: TextLike | None = None,
    spoiler: bool = False,
    display: MediaDisplay = MediaDisplay.AUTO,
    flexibility: Flexibility = Flexibility.NORMAL,
    ref: Ref | None = None,
) -> Media:
    """Preview paths, bytes, binary streams, or URLs, without reading local files yet.

    Bytes and unnamed streams need filename=. Metadata keywords describe a single
    source; for galleries, use media_item() on entries that need metadata.
    """
    description = None if description is None else Text(description)
    entries = tuple(source for source in sources if source is not None and source is not False)
    metadata = filename is not None or media_type is not None or description is not None or spoiler
    if metadata and (len(entries) != 1 or isinstance(entries[0], MediaItem)):
        msg = "media metadata requires one bare source; use media_item() for gallery entries"
        raise ValueError(msg)
    return Media(
        tuple(
            source
            if isinstance(source, MediaItem)
            else media_item(
                source,
                filename=filename,
                media_type=media_type,
                description=description,
                spoiler=spoiler,
            )
            for source in entries
        ),
        key,
        display,
        flexibility,
        ref=ref,
    )
