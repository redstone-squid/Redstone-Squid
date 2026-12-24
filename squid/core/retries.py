"""Retry limits shared by queues that depend on an outside service."""

OUTAGE_ATTEMPTS = 14
"""Failures before a queue gives up on work that only an outside service is holding up.

With the shared queue backoff, the last attempt comes about six hours after the first. Nothing
revives this work once it is dead-lettered unless its source changes, so retries have to outlast
an outage of Discord, object storage, or a model provider. One in August 2026 lasted five hours.
"""
