"""Shared attribute escaping for HTML renderers."""

from html import escape


def attribute(value: object) -> str:
    """Escape one value for a quoted HTML attribute."""
    return escape(str(value), quote=True)


__all__ = ["attribute"]
