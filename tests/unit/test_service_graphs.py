"""The checked bot and worker service graphs reject the drift an unchecked double would hide."""

from typing import override

import pytest

from squid.core.actors import ActingContext
from squid.core.diagnostics.application import ErrorReportService
from squid.runtime import BotApplication, WorkerApplication
from tests.support.services import bot_application, is_configured, worker_application


class _Reports(ErrorReportService):
    def __init__(self) -> None:
        pass


def test_empty_graphs_leave_services_unconfigured_and_optional_collaborators_absent() -> None:
    bot = bot_application()
    worker = worker_application()

    assert isinstance(bot, BotApplication)
    assert bot.schematic_summaries is None
    assert bot.open_topic_bridge is None
    assert bot.published_build_media is None
    assert not any(
        is_configured(getattr(bot, field))
        for field in BotApplication.__dataclass_fields__
        if field not in {"schematic_summaries", "open_topic_bridge", "published_build_media"}
    )
    assert isinstance(worker, WorkerApplication)
    assert worker.media_runner is None


def test_a_double_that_is_not_the_declared_service_is_rejected() -> None:
    class Impostor:
        async def record(self, error: BaseException) -> None:
            del error

    with pytest.raises(TypeError, match=r"error_reports needs a ErrorReportService, got Impostor"):
        bot_application(error_reports=Impostor())


def test_a_double_inventing_a_method_production_lacks_is_rejected() -> None:
    class Stale(_Reports):
        def content(self) -> bytes:
            return b""

    with pytest.raises(TypeError, match=r"Stale defines \['content'\]"):
        worker_application(error_reports=Stale())


def test_subclasses_are_accepted_as_configured() -> None:
    class Narrowed(_Reports):
        @override
        def __repr__(self) -> str:
            return "Narrowed"

    assert is_configured(bot_application(error_reports=Narrowed()).error_reports)


def test_an_unknown_field_is_rejected() -> None:
    with pytest.raises(TypeError, match=r"BotApplication has no fields \['api_keys'\]"):
        bot_application(api_keys=object())


def test_using_an_unconfigured_service_fails_naming_it() -> None:
    reports = bot_application().error_reports

    with pytest.raises(AssertionError, match=r"did not configure ErrorReportService; it read \.record"):
        _ = reports.record


async def test_an_unconfigured_maintenance_job_fails_when_run() -> None:
    with pytest.raises(AssertionError, match="did not configure this worker maintenance job"):
        await worker_application().purge_idempotency(context=ActingContext.worker("test-worker"))


def test_an_unconfigured_service_still_answers_isinstance() -> None:
    reports = bot_application().error_reports

    assert isinstance(reports, ErrorReportService)
