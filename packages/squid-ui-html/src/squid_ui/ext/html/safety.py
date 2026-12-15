"""Shared escaping and URL validation for HTML renderers."""

from html import escape
from urllib.parse import urlsplit


def attribute(value: object) -> str:
    """Escape one value for a quoted HTML attribute."""
    return escape(str(value), quote=True)


def safe_url(value: str) -> str | None:
    """Accept HTTP(S) references with a host, dropping malformed URLs during drawing."""
    try:
        parsed = urlsplit(value)
    except ValueError:
        return None
    return value if parsed.scheme in {"http", "https"} and parsed.hostname else None


__all__ = ["attribute", "safe_url"]
