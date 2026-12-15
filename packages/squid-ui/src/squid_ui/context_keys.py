"""Typed keys for shared values in a component tree."""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Generic, TypeVar


@dataclass(frozen=True, slots=True, eq=False)
class ContextKey[ValueT]:
    """A shared key through which a parent component provides a value to descendants.

    Pass the same key to provide and use during rendering.
    Keys compare by identity, so declare each shared key once: constructing another
    key with the same name does not retrieve the original value.

    Args:
        name: Diagnostic name for the provided value.
        cache_version: Projection that certifies when distinct values are interchangeable for
            component render caching. It must change whenever callbacks, authority, or any
            render-observable behavior changes. Without it, cache matching uses identity.
    """

    name: str
    cache_version: Callable[[ValueT], object] | None = field(default=None, repr=False)

    def matches(self, left: ValueT, right: ValueT) -> bool:
        """Whether two provided values may share a cached component render."""
        if left is right:
            return True
        if self.cache_version is None:
            return False
        try:
            version = self.cache_version
            return version(left) == version(right)
        except Exception:
            return False


# A point both accepts and returns values, so its element type must stay invariant.
ContributionT = TypeVar("ContributionT")


@dataclass(frozen=True, slots=True, eq=False)
class ExtensionPoint(Generic[ContributionT]):  # noqa: UP046 - PEP 695 would infer covariance.
    """A shared key for contributions. Declare it once and use it to read the ordered tuple."""

    name: str
