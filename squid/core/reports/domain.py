"""Why a member reports a published build or record, and what became of the report."""

from enum import StrEnum


class ReportKind(StrEnum):
    INCORRECT_DATA = "incorrect_data"
    INVALID = "invalid"
    """Not a real build, such as a meme or a shitpost."""
    WRONG_CATEGORY = "wrong_category"
    BETTER_BUILD = "better_build"
    """Another build should hold a record, perhaps one nobody has submitted. The only kind filed on records."""


class ReportStatus(StrEnum):
    OPEN = "open"
    ACTIONED = "actioned"
    DISMISSED = "dismissed"
