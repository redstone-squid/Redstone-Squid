"""Post rendering and reconciliation usually run from a queued refresh."""

from collections.abc import Iterator

import pytest

from squid.core.actors import ActingContext, current_acting_context


@pytest.fixture(autouse=True)
def reconciliation_context() -> Iterator[None]:
    with current_acting_context.set(ActingContext.worker("discord.post-reconciliation")):
        yield
