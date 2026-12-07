"""The process-wide cache behind suggestion providers."""

from collections.abc import Hashable

from squid.core.cache import TtlCache
from squid.core.suggestions.application import Candidate

type SuggestionCache = TtlCache[Hashable, tuple[Candidate, ...]]
"""Candidate lists shared by every provider, keyed by provider and its parameters."""
