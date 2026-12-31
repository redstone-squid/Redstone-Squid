"""Fresh, disposable Discord screens for each preview tab."""

import inspect
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any, Literal, override
from unittest.mock import AsyncMock
from uuid import UUID

import anyio
from fluent.syntax import FluentParser, FluentSerializer, ast
from fluent.syntax.visitor import Transformer
from whenever import Instant

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.app import RedstoneSquid
from squid.bot.catalogue.record_display import RecordResults
from squid.bot.routes import AppNode, AppRequest
from squid.bot.submission.build_card import build_card
from squid.bot.submission.ui.build_edit import BuildEditScreen
from squid.bot.submission.ui.impact import ImpactScreen
from squid.bot.voting.poll_composer import PollComposer
from squid.bot.voting.poll_list import ListedPoll, PollListScreen
from squid.bot.voting.poll_manage import PollManageScreen
from squid.bot.voting.poll_review import PollReviewScreen
from squid.core.actors import UserActor
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.domain.release_claims import BuildCompatibility, EditionClaims, ReleaseClaim
from squid.core.builds.models import Door
from squid.core.catalogue.domain import FormalHeading
from squid.core.i18n import localization_for
from squid.core.permissions.domain.catalogue import VOTE_POLL_CLOSE_ANY, VOTE_POLL_RECOUNT
from squid.core.records.application.preview import BuildProposal, PreviewRecord, RecordPreview, RecordPreviews
from squid.core.records.domain import RecordCriterion
from squid.core.submissions.application.intake import SuppliedAttachment
from squid.core.submissions.domain.intake import IntakeStatus
from squid.core.voting.application import VoteService
from squid.core.voting.domain import (
    DEFAULT_GENERIC_EMOJIS,
    CastVoteResult,
    VoteMessage,
    Voter,
    VoteSelection,
    VoteSessionSnapshot,
    VoteStatus,
)
from squid_i18n import Localization
from squid_ui.ext.discord import ResponseSpec, Screen
from squid_ui.ext.discord.target_types import ComponentsV2Target
from tests.support.build_editor import BuildEditor, example_door
from tests.support.catalogue import catalogue_name
from tests.support.discord import FakeClient
from tests.support.draft_editor import Intake, open_editor, setup
from tests.support.review_inbox import review_inbox
from tests.support.services import bot_application
from tests.support.starboard_screen import starboard_settings, stars
from tests.support.tag_library import tag_library
from tests.support.voting import poll_snapshot


class SampleRecords(RecordPreviews):
    def __init__(self, mode: Literal["ready", "empty", "delayed", "failed"] = "ready") -> None:
        self.mode = mode
        self.delay = 0.0
        self.fail_once = False
        self.records = (
            PreviewRecord(
                None, "Java", catalogue_name("Smallest 2x2 door"), RecordCriterion.SMALLEST, None, "holds", (), ()
            ),
            PreviewRecord(
                None, "Java", catalogue_name("Fastest 2x2 door"), RecordCriterion.FASTEST, None, "shares", (), ()
            ),
        )

    @override
    async def proposal(self, proposal: BuildProposal | None = None) -> RecordPreview:
        if self.delay:
            await anyio.sleep(self.delay)
        if self.mode == "delayed":
            await anyio.sleep(3)
        if self.mode == "failed" or self.fail_once:
            self.fail_once = False
            message = "Record comparison timed out."
            raise TimeoutError(message)
        records = () if self.mode == "empty" else self.records
        return RecordPreview(1, datetime.now(UTC), (), records, compared=True)


def editor(*, submitter: bool = False, staged: bool = False, conflict: bool = False) -> BuildEditScreen:
    build = example_door()
    if submitter:
        build.submission_status = BuildStatus.APPROVED
    screen = BuildEditor(build, showcase_only=submitter, records=SampleRecords()).screen
    if staged or conflict:
        screen.workspace.prefill({"description": "Opens in eight game ticks."})
    if conflict:
        # Simulate another save after the workspace captured its base revision.
        build.revision += 1
        screen.confirming = True
    return screen


class Counter(Screen):
    count: int = ui.state(0)

    @override
    def render(self) -> ui.LayoutNode:
        return ui.section(
            ui.paragraph(str(self.count)),
            ui.actions(ui.action("Add", self.add, key="add"), key="counter-actions", overflow="menu"),
            title=ui.heading("Counter"),
        )

    async def add(self, _event: ui.PressEvent) -> None:
        self.count += 1


class CataloguePreview(Screen[None, Any, RedstoneSquid]):
    """The record and build components that catalogue screens share."""

    policy = ResponseSpec(audience="personal")

    @override
    def setup(self) -> None:
        heading = FormalHeading("Smallest 2x2 Seamless Door", "Observerless")
        holders = tuple(range(42, 72))
        published = RecordResults(
            heading, RecordCriterion.SMALLEST, holders, self._open_holder, build_kind=BuildKind.DOOR
        )
        search = RecordResults(
            heading,
            RecordCriterion.SMALLEST,
            holders,
            self._open_holder,
            render_line=lambda line: (
                ui.md(t"Smallest **2x2** Seamless Door") if line == heading.first_line else ui.plain(line)
            ),
            current_holder=holders[0],
        )
        build = Door(
            id=holders[0],
            submission_status=BuildStatus.APPROVED,
            width=3,
            height=4,
            depth=2,
            door_width=2,
            door_height=2,
            door_depth=1,
            normal_opening_time=8,
            component_restrictions=["Observerless"],
            release_declaration=BuildCompatibility(
                (EditionClaims("Java", (ReleaseClaim("from", "1.20.0"),)),)
            ).to_json(),
        )
        self.tabs = widgets.Tabs[ComponentsV2Target, AppRequest](
            (
                widgets.Tab("published", "Published record", published),
                widgets.Tab("search", "Search result", search),
                widgets.Tab[ComponentsV2Target, AppRequest]("build", "Build card", build_card(build)),
            ),
            key="catalogue-preview",
        )

    @override
    def render(self) -> tuple[AppNode, ...]:
        return (self.tabs,)

    async def _open_holder(self, build_id: int, event: ui.PressEvent[AppRequest]) -> None:
        await event.notice(f"Sample holder #{build_id}")


def poll_composer(*, allow_network: bool = False) -> PollComposer:
    async def palette(_guild_id: int) -> tuple[str, ...]:
        return DEFAULT_GENERIC_EMOJIS

    async def publish(*_: object) -> None:
        pass

    return PollComposer(
        palette, lambda _: True, publish, author_discord_id=1, guild_id=1, channel_id=1, allow_network=allow_network
    )


def poll_review(*questions: str, may_settle: bool = True) -> PollReviewScreen:
    polls: list[VoteSessionSnapshot] = []
    for number, question in enumerate(questions, 1):
        poll = poll_snapshot(
            id=number,
            status=VoteStatus.REVIEW,
            question=question,
            guild_id=10,
            messages=(VoteMessage(100 + number, 30, 10),),
            selections=tuple(
                VoteSelection(Voter.discord(voter), 10, "one" if voter < 3 else "two", None, 1.0) for voter in range(4)
            ),
        )
        assert poll.poll is not None
        ended = Instant.now().subtract(hours=number)
        polls.append(
            replace(
                poll,
                poll=replace(poll.poll, voting_ended_at=ended, unreadable_cards=(100 + number, 999), count_attempts=3),
            )
        )
    votes = AsyncMock(spec=VoteService)
    votes.pending_reviews.side_effect = lambda _guild_id: tuple(polls)

    def settle(status: VoteStatus) -> Any:
        async def decide(snapshot: VoteSessionSnapshot, **_: object) -> CastVoteResult:
            if status is not VoteStatus.REVIEW:
                polls[:] = [poll for poll in polls if poll.id != snapshot.id]
            return CastVoteResult(replace(snapshot, status=status), just_closed=status is VoteStatus.CLOSED)

        return decide

    votes.retry_poll_count.side_effect = settle(VoteStatus.REVIEW)
    votes.finalize_poll.side_effect = settle(VoteStatus.CLOSED)
    votes.reopen_poll.side_effect = settle(VoteStatus.OPEN)
    votes.void_poll.side_effect = settle(VoteStatus.VOID)
    node = VOTE_POLL_CLOSE_ANY if may_settle else VOTE_POLL_RECOUNT
    actor = UserActor(account_id=7, discord_user_id=70, guild_id=10, capabilities=frozenset({node.name}))
    client = FakeClient.serving(bot_application(votes=votes), refresh_posts=AsyncMock())
    return PollReviewScreen(client, AsyncMock(return_value=actor), recount=AsyncMock())


def poll_list(*, empty: bool = False) -> PollListScreen:
    now = Instant.now()
    polls = [
        ListedPoll(
            poll_snapshot(
                id=number,
                question=question,
                deadline=now.add(hours=hours),
                status=VoteStatus.OPEN if hours > 0 else VoteStatus.CLOSED,
            ),
            f"https://discord.com/channels/10/30/{number}",
            voted=voted,
        )
        for number, (question, hours, voted) in enumerate(
            (
                ("Which door should we feature next?", 5, True),
                ("Move build night to Saturday?", 50, False),
                ("Best piston sound?", -30, True),
            ),
            1,
        )
    ]
    return PollListScreen(() if empty else polls)


def poll_manage() -> PollManageScreen:
    votes = AsyncMock(spec=VoteService)

    async def change(snapshot: VoteSessionSnapshot, **changes: Any) -> CastVoteResult:
        assert snapshot.poll is not None
        poll = replace(
            snapshot.poll,
            question=changes["question"],
            description=changes["description"],
            edited_at=Instant.now(),
        )
        if (seconds := changes["duration_seconds"]) is not None:
            poll = replace(poll, deadline=Instant.now().add(seconds=seconds))
        return CastVoteResult(replace(snapshot, poll=poll))

    snapshot = poll_snapshot(question="Which door shuold we feature next?", guild_id=10, author_account_id=7)
    votes.edit_poll.side_effect = change
    votes.cancel_poll.return_value = CastVoteResult(replace(snapshot, status=VoteStatus.VOID))
    votes.close.return_value = CastVoteResult(replace(snapshot, status=VoteStatus.CLOSED), just_closed=True)
    client = FakeClient.serving(bot_application(votes=votes), refresh_posts=AsyncMock())
    actor = UserActor(account_id=7, discord_user_id=70, guild_id=10)
    return PollManageScreen(client, AsyncMock(return_value=actor), snapshot, recount=AsyncMock())


type PreviewScreen = Screen[Any, Any, Any]


async def draft(files: int = 7) -> PreviewScreen:
    application, drafts = setup("door")
    intake = application.submission_intake
    assert isinstance(intake, Intake)
    intake.files = tuple(
        SuppliedAttachment(UUID(int=i), f"door-{i}.png", "image", IntakeStatus.READY) for i in range(1, files + 1)
    )
    return await open_editor(application, drafts)


class _Expand(Transformer):
    """Lengthen translated prose before planning, preserving Fluent expressions."""

    def visit_TextElement(self, node: ast.TextElement) -> ast.TextElement:
        node.value = "".join(c * 2 if c in "aeiou" else c for c in node.value)
        return node


@lru_cache(maxsize=8)
def preview_locale(locale: str, *, expand: bool) -> Localization:
    value = localization_for(locale)
    if not expand:
        return value

    def expanded(resources: tuple[str, ...]) -> tuple[str, ...]:
        result = []
        for source in resources:
            resource = FluentParser().parse(source)
            _Expand().visit(resource)
            result.append(FluentSerializer().serialize(resource))
        return tuple(result)

    return Localization(locale, expanded(value.resources), expanded(value.source_resources))


SCREENS: dict[str, dict[str, Callable[[], PreviewScreen | Awaitable[PreviewScreen]]]] = {
    "DraftEditorScreen": {"Attachments": draft},
    "BuildEditScreen": {
        "Moderator": editor,
        "Unsaved changes": lambda: editor(staged=True),
        "Concurrent save": lambda: editor(conflict=True),
        "Submitter · tags only": lambda: editor(submitter=True),
    },
    "ImpactScreen": {
        "Two records": lambda: ImpactScreen(SampleRecords().proposal),
        "No matches": lambda: ImpactScreen(SampleRecords("empty").proposal),
        "Loading · 3 seconds": lambda: ImpactScreen(SampleRecords("delayed").proposal),
        "Comparison failed": lambda: ImpactScreen(SampleRecords("failed").proposal),
    },
    "PollReviewScreen": {
        "One poll": lambda: poll_review("Which door should we feature next?"),
        "Two polls": lambda: poll_review("Which door should we feature next?", "Move build night to Saturday?"),
        "Can only recount": lambda: poll_review("Which door should we feature next?", may_settle=False),
        "Nothing waiting": poll_review,
    },
    "PollListScreen": {"Polls": poll_list, "No polls": lambda: poll_list(empty=True)},
    "PollManageScreen": {"Author": poll_manage},
    "PollComposer": {"Member": poll_composer, "Network staff": lambda: poll_composer(allow_network=True)},
    "StarboardScreen": {
        "Staff": starboard_settings,
        "Read only": lambda: starboard_settings(staff=False),
        "No starboards": lambda: starboard_settings(empty=True),
    },
    "StarsScreen": {"One board": stars, "Two boards": lambda: stars(boards=2)},
    "ReviewInbox": {"Staff": review_inbox},
    "TagsScreen": {"Staff": tag_library, "Member": lambda: tag_library(staff=False)},
    "catalogue": {"Sample catalogue": CataloguePreview},
    "counter": {"Zero": Counter},
}


async def scenario_screen(screen: str, scenario: str, options: Mapping[str, str]) -> PreviewScreen:
    if screen == "DraftEditorScreen":
        return await draft(max(0, min(25, int(options.get("files", "7")))))
    if screen == "ImpactScreen" and scenario == "Two records":
        records = SampleRecords()
        records.fail_once = options.get("fail") == "on"
        records.delay = max(0, min(5000, int(options.get("delay", "0")))) / 1000
        return ImpactScreen(records.proposal)
    created = SCREENS[screen][scenario]()
    return await created if inspect.isawaitable(created) else created
