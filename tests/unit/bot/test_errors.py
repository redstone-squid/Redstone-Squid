"""Discord error adapter tests."""

from collections.abc import Iterator

import pytest

import squid_ui.ext.discord as sd
from squid.bot.errors import (
    handle_interaction_error,
)
from squid.core.builds.errors import BuildNotFoundError
from squid.core.errors import InternalError
from squid.core.observability import bind_correlation_id, unbind_correlation_id
from tests.support.diagnostics import RecordingReports
from tests.support.discord import make_interaction, make_layout_bot


@pytest.fixture
def error_correlation() -> Iterator[str]:
    identifier = "b" * 32
    token = bind_correlation_id(identifier)
    try:
        yield identifier
    finally:
        unbind_correlation_id(token)


async def test_unexpected_error_redacts_reports_logs_and_response_without_mutating_context(
    error_correlation: str, caplog: pytest.LogCaptureFixture
) -> None:
    reports = RecordingReports()
    discord_id = 987654321098765432
    error = InternalError(
        "database password leaked",
        context={
            "discord_id": discord_id,
            "minecraft_uuid": "11111111-1111-1111-1111-111111111111",
            "attempts": [{"resolved_by_discord_id": discord_id, "job_id": 17}],
        },
    )
    harness = make_interaction(user_id=discord_id, guild_id=3, channel_id=4, error_reports=reports)

    await handle_interaction_error(harness.interaction, error, surface="command")

    (report,) = reports.calls
    assert report["correlation_id"] == error_correlation
    assert report["reference"] == error_correlation[:12]
    assert report["surface"] == "command"
    assert report["origin"] == "unknown command"
    safe_context = {
        "command": None,
        "guild_id": 3,
        "channel_id": 4,
    }
    safe_application_context = {
        "minecraft_uuid": "11111111-1111-1111-1111-111111111111",
        "attempts": [{"job_id": 17}],
    }
    assert report["context"] == {**safe_context, "application_context": safe_application_context}
    (record,) = [record for record in caplog.records if record.name == "squid.bot.errors"]
    assert str(discord_id) not in record.getMessage()
    assert repr(safe_context) in record.getMessage()
    assert repr(safe_application_context) in record.getMessage()
    assert error_correlation in record.getMessage()
    assert error.context["discord_id"] == discord_id
    (response,) = harness.send_initial.records
    rendered = str(response.kwargs["view"].to_components())
    assert "database password leaked" not in rendered
    assert error_correlation[:12] in rendered
    assert error_correlation[:13] not in rendered


async def test_interaction_error_completes_a_public_defer_in_place() -> None:
    """A public "thinking" placeholder is edited, not answered with an ephemeral follow-up."""
    harness = sd.testing.InteractionHarness(client=make_layout_bot())
    request = await sd.request(harness.source)
    await request.defer("public")

    await handle_interaction_error(harness.source, BuildNotFoundError(42), surface="command")

    harness.edit_original_response.assert_awaited_once()
    harness.followup.send.assert_not_awaited()
