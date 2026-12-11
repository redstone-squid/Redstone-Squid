"""Shared parsing for submission text inputs across commands and forms."""


def split_values(value: str) -> list[str]:
    """Split a comma-separated value, trimming entries and discarding empty ones."""
    return [item for entry in value.split(",") if (item := entry.strip())]


def optional_text(value: str) -> str | None:
    """Trim optional text and normalize an empty value to ``None``."""
    return value.strip() or None
