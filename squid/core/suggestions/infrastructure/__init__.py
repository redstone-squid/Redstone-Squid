"""Suggestion provider adapters."""

from squid.core.suggestions.infrastructure.cache import SuggestionCache
from squid.core.suggestions.infrastructure.repository import (
    DocumentEntry,
    PostgresSuggestionRepository,
    TagEntry,
)

__all__ = [
    "DocumentEntry",
    "PostgresSuggestionRepository",
    "SuggestionCache",
    "TagEntry",
]
