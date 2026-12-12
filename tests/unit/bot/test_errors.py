"""Discord error adapter tests."""

from collections.abc import AsyncIterator, Iterator

import discord
import pytest

import squid_ui.ext.discord as sd
from squid.bot.errors import (
    SquidCommandTree,
    _safe_log_context,
    build_error_notice,
    handle_interaction_error,
)
from squid.core.builds.errors import BuildNotFoundError
from squid.core.errors import InternalError
from squid.core.observability import bind_correlation_id, unbind_correlation_id
from squid_ui.content.text import Localization
from tests.support.diagnostics import RecordingReports
from tests.support.discord import make_interaction, make_layout_bot


@pytest.fixture
async def command_tree() -> AsyncIterator[SquidCommandTree[discord.Client]]:
    async def localize(_source: object) -> Localization:
        return Localization(locale="en-GB")

    async with discord.Client(intents=discord.Intents.none()) as client:
        runtime = sd.install(client, sd.Config(localization=localize))
        try:
            yield SquidCommandTree(client)
        finally:
            await runtime.close()


@pytest.fixture
def error_correlation() -> Iterator[str]:
    identifier = "b" * 32
    token = bind_correlation_id(identifier)
    try:
        yield identifier
    finally:
        unbind_correlation_id(token)


def test_log_context_redaction_recurses_through_supported_containers() -> None:
    context: dict[str, object] = {
        "discord_id": 1,
        "DISCORD_USER_ID": 2,
        "user_id": 3,
        "owner_discord_id": 4,
        "safe": [
            {"discord_id": 5, "job_id": 6, 8: "non-string mapping keys are not safe diagnostic fields"},
            ({"user_id": 7, "state": "ready"},),
        ],
    }

    assert _safe_log_context(context) == {
        "safe": [
            {"job_id": 6},
            ({"state": "ready"},),
        ]
    }


def test_domain_error_presentation_exposes_only_public_detail() -> None:
    error = BuildNotFoundError(42)

    notice = build_error_notice(error)

    assert notice.title.resolve() == "Resource not found"
    assert notice.detail.resolve() == "Build not found. Check the build ID and try again."
    assert notice.error_id is None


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
