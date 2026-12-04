"""Why a member reports a published build, and what became of the report."""

from enum import StrEnum


class ReportKind(StrEnum):
    INCORRECT_DATA = "incorrect_data"
    INVALID = "invalid"
    """Not a real build, such as a meme or a shitpost."""
    WRONG_CATEGORY = "wrong_category"


class ReportStatus(StrEnum):
    OPEN = "open"
    ACTIONED = "actioned"
    DISMISSED = "dismissed"
