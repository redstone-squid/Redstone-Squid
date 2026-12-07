"""Bind one queue delivery to its worker without retaining a usable lease token."""

from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from hashlib import sha256
from uuid import UUID

from squid.core.actors import ActingContext, current_acting_context

current_claim_reference: ContextVar[str | None] = ContextVar("current_claim_reference", default=None)


@contextmanager
def worker_execution(name: str, claim_token: UUID | None = None) -> Generator[ActingContext]:
    """Start a distinct invocation; its claim reference joins the persisted queue history."""
    reference = sha256(claim_token.bytes).hexdigest() if claim_token is not None else None
    context = ActingContext.worker(name)
    with current_acting_context.set(context), current_claim_reference.set(reference):
        yield context
