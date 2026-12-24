"""Media presentation choices shared by authoring, scenes and rendering."""

from enum import IntEnum


class ThumbnailSize(IntEnum):
    """How large Discord draws a thumbnail. Responsive sizes shrink on narrow layouts such as mobile."""

    LARGE_RESPONSIVE = 0
    LARGE = 1
    MEDIUM_RESPONSIVE = 2
    MEDIUM = 3
    SMALL = 4
