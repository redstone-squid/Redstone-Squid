"""Content revisions for enumerable suggestions and submission choices."""

import hashlib
import json
from collections.abc import Sequence
from typing import Protocol

from squid.core.versions.domain import Edition


class RevisionedOption(Protocol):
    @property
    def value(self) -> str: ...
    @property
    def label(self) -> str: ...
    @property
    def value_type(self) -> str | None: ...
    @property
    def edition(self) -> Edition | None: ...


def content_revision(items: Sequence[RevisionedOption]) -> int:
    """Hash ordered choice data, preserving revisions for options without an edition."""
    rows: list[tuple[str | None, ...]] = []
    for item in items:
        row = (item.value, item.label)
        if (count := getattr(item, "build_count", None)) is not None:
            rows.append((*row, item.value_type, item.edition, getattr(item, "description", None), str(count)))
        elif item.edition is not None:
            rows.append((*row, item.value_type, item.edition))
        elif item.value_type is not None:
            rows.append((*row, item.value_type))
        else:
            rows.append(row)
    payload = json.dumps(rows, separators=(",", ":")).encode()
    return int.from_bytes(hashlib.sha256(payload).digest()[:8], "big") or 1
