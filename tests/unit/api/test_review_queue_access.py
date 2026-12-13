"""Submitting an accuracy report grants no access to the review inbox."""

import pytest

from squid.api.security import Caller
from squid.api.v1.review_queues import list_items, list_queues
from squid.core.errors import AuthorizationError
from squid.core.permissions.domain.catalogue import REPORT_SUBMIT
from squid.core.review_queues import pending_counts
from tests.unit.api.fakes import build_application, credential_nodes


async def test_member_discovers_only_report_intake() -> None:
    caller = Caller(kind="account", subject="account:7", nodes=credential_nodes("**"), account_id=7)
    application = build_application()
    queues = await list_queues.fn(caller, application)
    assert [(q.key, q.pending_path, q.submit_path) for q in queues] == [("reports", None, "/v1/review-queues/reports")]
    with pytest.raises(AuthorizationError):
        await list_items.fn("reports", caller, application)
    assert await pending_counts(application, caller.context().effective) == {}


async def test_credential_must_also_allow_submission() -> None:
    caller = Caller(kind="cli", subject="account:7", nodes=credential_nodes("vote.**"), account_id=7)
    assert not caller.credential_allows(REPORT_SUBMIT)
    assert await list_queues.fn(caller, build_application()) == []
