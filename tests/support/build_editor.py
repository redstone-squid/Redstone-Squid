"""A saved build and an isolated editor for Discord tests and interactive previews."""

from typing import override

from squid.bot.submission.build_card import build_card
from squid.bot.submission.ui.build_edit import BuildEditScreen
from squid.core.builds.application import BuildService
from squid.core.builds.application.staged_edits import StagedAnswers, StagedBuildEdits
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.credits import name_credits
from squid.core.builds.models import Build, BuildLink, Door
from squid.core.messages.domain import MessageRef
from squid.core.records.application.preview import RecordPreviews
from squid_ui.ext.discord.testing import AsyncCallRecorder
from tests.support.build_edit_runner import BuildEditRecorder, build_edit_actor, edit_workspace
from tests.support.discord import FakeClient
from tests.support.services import bot_application, unconfigured
from tests.support.tags import assign_tags, official_tag


class InMemoryStagedEdits(StagedBuildEdits):
    """Hold one editor's unsaved changes."""

    def __init__(self) -> None:
        self.answers: StagedAnswers = {}

    @override
    async def get(self, build_id: int) -> StagedAnswers:
        return self.answers

    @override
    async def save(self, build_id: int, answers: StagedAnswers) -> None:
        self.answers = answers


def example_door() -> Build:
    build = Door(
        id=7,
        submission_status=BuildStatus.PENDING,
        width=5,
        height=6,
        depth=7,
        door_width=2,
        door_height=2,
        door_depth=1,
        orientation="Door",
        credits=name_credits(["Builder"], legacy=True),
        unresolved_versions="1.20+",
        versions=["Java 1.20"],
        links=[BuildLink(url="https://example.com/build.png", media_type="image")],
        extra_info={},
        source_messages=(MessageRef(id=3, guild_id=1, channel_id=2),),
    )
    return assign_tags(build, official_tag("Regular", "pattern"), official_tag("Observerless", "component"))


class BuildEditor(BuildService):
    def __init__(self, build: Build, *, showcase_only: bool = False, records: RecordPreviews | None = None) -> None:
        self.runner = BuildEditRecorder(build)
        services = bot_application(
            builds=self, edits=self.runner, record_previews=records or unconfigured(RecordPreviews)
        )
        self.screen = BuildEditScreen(
            edit_workspace(build, showcase_only=showcase_only),
            build,
            FakeClient.serving(services),
            actor=build_edit_actor,
            authorize=AsyncCallRecorder(result=True),
            render_build=build_card,
            refresh_posts=AsyncCallRecorder(),
        )

    @override
    async def get(self, build_id: int) -> Build:
        assert build_id == self.runner.build.id
        return self.runner.build
