"""Keep parsed production sources only while architecture checks use them."""

from collections.abc import Iterator

import pytest

from tests.support.source_tree import clear_source_cache


@pytest.fixture(scope="package", autouse=True)
def source_cache_lifetime() -> Iterator[None]:
    yield
    clear_source_cache()
