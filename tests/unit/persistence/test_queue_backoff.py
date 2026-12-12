"""Shared exponential retry delays and their cap."""

from squid.core.persistence.queue import BASE_RETRY_DELAY, MAX_RETRY_DELAY, retry_delay


def test_retry_delay_doubles_until_it_reaches_the_cap() -> None:
    assert retry_delay(2) == BASE_RETRY_DELAY * 2
    assert retry_delay(10_000) == MAX_RETRY_DELAY
