"""Historical imports preserve authors, bound work, and keep previews read-only."""

from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock
from uuid import uuid4

import discord
import pytest

from scripts import populate_db_with_logs_historical_messages as importer
from squid.core.accounts.models import Account
from squid.core.actors import ActingContext, UserActor, WorkerActor
from squid.core.builds.application import BuildInferenceInput
from squid.core.builds.application.inference import InferredSpec
from squid.core.builds.domain import BuildSpec
from squid.core.submissions.application.inference_runs import InferenceCandidate, InferenceStatus
from squid.runtime import BotApplication


def message(identifier: int, author: int = 1, *, bot: bool = False, reply: int | None = None) -> discord.Message:
    return cast(
        discord.Message,
        SimpleNamespace(
            id=identifier,
            author=SimpleNamespace(id=author, bot=bot, display_name=f"Builder {author}", name=f"builder{author}"),
            content=f"Build log message {identifier}",
            channel=SimpleNamespace(id=42),
            guild=None,
            attachments=(),
            mentions=(),
            created_at=datetime(2026, 1, 1, tzinfo=UTC) + timedelta(seconds=identifier),
            reference=SimpleNamespace(message_id=reply) if reply is not None else None,
        ),
    )


class Channel:
    id = 42

    def __init__(self, messages: list[discord.Message]) -> None:
        self.messages = messages
        self.history_options: dict[str, object] = {}

    async def history(self, **kwargs: object) -> AsyncIterator[discord.Message]:
        self.history_options = kwargs
        for item in self.messages:
            yield item


def opening(
    application: BotApplication, opened: list[ActingContext] | None = None
) -> Callable[[ActingContext], BotApplication]:
    """Open `application` for every acting context, as the runtime opens one per author, recording each context."""

    def open_for(context: ActingContext) -> BotApplication:
        if opened is not None:
            opened.append(context)
        return application

    return open_for


def application(*, consent: bool = True) -> BotApplication:
    account = Account(id=7, discord_build_indexing_enabled=consent)
    return cast(
        BotApplication,
        SimpleNamespace(
            accounts=SimpleNamespace(
                get_account_by_identity=AsyncMock(return_value=account),
                get_or_create_identity=AsyncMock(return_value=account),
            ),
            submission_inference=SimpleNamespace(
                public_status=AsyncMock(side_effect=[None, InferenceStatus(42, None, 1, "completed", ("a", "b"))]),
                resume=AsyncMock(return_value=None),
                infer=AsyncMock(
                    side_effect=lambda run_id, owner, *_args, **_kwargs: tuple(
                        InferenceCandidate(uuid4(), run_id, owner, BuildSpec(), ()) for _ in range(2)
                    )
                ),
            ),
            messages=SimpleNamespace(observe=AsyncMock()),
            builds=SimpleNamespace(list_ids_for_source_message=AsyncMock(return_value=[])),
            build_inference=SimpleNamespace(
                infer=AsyncMock(return_value=[InferredSpec(BuildSpec(), ()), InferredSpec(BuildSpec(), ())])
            ),
        ),
    )


async def test_grouping_preserves_every_author_and_context() -> None:
    history = [message(1), message(2), message(3, 2), message(4), message(5, 99, bot=True), message(6)]
    channel = Channel(history)
    bundles = [
        item async for item in importer.iter_bundles(cast(discord.TextChannel, channel), importer.ImportOptions("x"))
    ]
    assert [[item.id for item in bundle.primary] for bundle in bundles] == [[1, 2], [3], [4], [6]]
    assert [item.id for item in bundles[-1].preceding] == [3, 4, 5]


async def test_dry_run_only_calls_unretained_inference() -> None:
    runtime = application()
    result = await importer.process_group(
        importer.MessageBundle((message(2),), (message(1, author=8),)),
        opening(runtime),
        importer.ImportOptions("x", dry_run=True),
    )
    assert result.inferred_candidates == 2
    assert result.processed == 1
    retained = cast(AsyncMock, runtime.submission_inference.infer)
    retained.assert_not_awaited()
    infer = cast(AsyncMock, runtime.build_inference.infer)
    infer.assert_awaited_once()
    call = infer.await_args
    assert call is not None
    (inputs,) = call.args
    assert isinstance(inputs, BuildInferenceInput)
    assert [(item.message_id, item.content) for item in inputs.primary] == [(2, "Build log message 2")]
    assert [item.message_id for item in inputs.context] == [1]


async def test_unconsented_author_is_skipped_before_inference() -> None:
    runtime = application(consent=False)
    result = await importer.process_group(
        importer.MessageBundle((message(1),), ()), opening(runtime), importer.ImportOptions("x")
    )
    assert result.skipped_indexing_disabled == 1
    cast(AsyncMock, runtime.submission_inference.public_status).assert_not_awaited()
    cast(AsyncMock, runtime.accounts.get_or_create_identity).assert_not_awaited()


async def test_real_import_uses_the_shared_retained_run() -> None:
    bundle = importer.MessageBundle((message(1),), ())
    runtime = application()
    run_id = importer.message_bundle_run_id(bundle.primary)
    opened: list[ActingContext] = []
    result = await importer.process_group(
        bundle, opening(runtime, opened), importer.ImportOptions("x", include_images=False)
    )

    assert result.processed == 1
    assert result.inferred_candidates == 2
    cast(AsyncMock, runtime.submission_inference.resume).assert_awaited_once_with(run_id)
    assert (opened[-1].operator, opened[-1].effective) == (
        WorkerActor(worker_name="historical-import"),
        UserActor(account_id=7, discord_user_id=1),
    )
    infer = cast(AsyncMock, runtime.submission_inference.infer)
    infer.assert_awaited_once()
    call = infer.await_args
    assert call is not None
    actual_run, owner, inputs = call.args
    assert (actual_run, owner) == (run_id, 7)
    assert isinstance(inputs, BuildInferenceInput)
    assert [item.message_id for item in inputs.primary] == [1]
    assert not inputs.images
    assert call.kwargs == {"model": "x", "reasoning_effort": None, "source_files": ()}
    # Resuming and inferring share the author's one invocation.
    assert len({context.invocation_id for context in opened if context.effective != context.operator}) == 1


async def test_retained_run_resumes_even_when_a_candidate_is_already_saved(monkeypatch: pytest.MonkeyPatch) -> None:
    runtime = application()
    monkeypatch.setattr(
        runtime.submission_inference,
        "public_status",
        AsyncMock(return_value=InferenceStatus(42, None, 1, "completed", ("a", "b"))),
    )
    lookup = AsyncMock(return_value=[42])
    monkeypatch.setattr(runtime.builds, "list_ids_for_source_message", lookup)
    ingest = AsyncMock(return_value=uuid4())
    monkeypatch.setattr(importer, "ingest_message_bundle", ingest)
    result = await importer.process_group(
        importer.MessageBundle((message(1), message(2)), ()), opening(runtime), importer.ImportOptions("x")
    )
    assert result.processed == 1
    assert result.inferred_candidates == 2
    lookup.assert_not_awaited()
    ingest.assert_awaited_once()


async def test_resume_skips_completed_channels_and_continues_to_later_channels(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(importer.discord, "TextChannel", Channel)
    channels = {identifier: Channel([]) for identifier in [41, 42, 43]}
    for identifier, channel in channels.items():
        channel.id = identifier
    fetch = AsyncMock(side_effect=lambda identifier: channels[identifier])
    client = cast(discord.Client, SimpleNamespace(fetch_channel=fetch))
    process = AsyncMock(return_value=importer.ImportSummary(groups=1, processed=1))
    monkeypatch.setattr(importer, "process_channel", process)

    result = await importer.run_import(
        client, opening(application()), [41, 42, 43], importer.ImportOptions("x", resume_channel=42, resume_from=3)
    )

    assert [call.args[0] for call in fetch.await_args_list] == [42, 43]
    assert result.processed == 2
