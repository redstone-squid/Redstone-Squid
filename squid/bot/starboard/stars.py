"""Browse what a starboard has collected: the highest scores, or one at random."""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from functools import partial
from typing import Any, override

import discord
from whenever import Instant

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.app import RedstoneSquid
from squid.bot.frame import ScreenFrame
from squid.bot.page_source import PageSource
from squid.bot.starboard.render import starred_message
from squid.bot.starboard.visibility import hidden_from_readers
from squid.bot.ui import tr, truncate_display_text
from squid.core.concurrency import DISCORD_FANOUT_LIMIT, run_all
from squid.core.pagination import Page, PageSelector
from squid.core.starboard.application import StarredPost
from squid.core.starboard.models import StarboardConfig
from squid_i18n import Text, emoji_text, md, mention, timestamp_text
from squid_ui.ext.discord import Request, ResponseSpec, Screen, SessionSpec
from squid_ui.ext.discord.target_types import ComponentsV2Target

type _Node = ui.LayoutNode[ComponentsV2Target, Request]

_PAGE_SIZE = 5
"""Each row fetches its message from Discord, so pages stay short."""

_SNIPPET_LENGTH = 120


class Period(StrEnum):
    """How recently a message was written."""

    ALL = "all"
    YEAR = "year"
    MONTH = "month"
    WEEK = "week"

    @property
    def since(self) -> Instant | None:
        days = {Period.YEAR: 365, Period.MONTH: 30, Period.WEEK: 7}.get(self)
        return None if days is None else Instant.now().subtract(hours=24 * days)


_PERIOD_LABELS: dict[Period, Text] = {
    Period.ALL: tr(t"stars-period-all = All time"),
    Period.YEAR: tr(t"stars-period-year = Past year"),
    Period.MONTH: tr(t"stars-period-month = Past month"),
    Period.WEEK: tr(t"stars-period-week = Past week"),
}


@dataclass(frozen=True, slots=True)
class ReadableBoard:
    """A starboard whose channel the reader can open."""

    config: StarboardConfig
    channel: discord.TextChannel

    @classmethod
    def among(
        cls, boards: Sequence[StarboardConfig], reader: discord.Member, *, allow_nsfw: bool
    ) -> tuple[ReadableBoard, ...]:
        """The boards `reader` can open, leaving age-restricted ones out unless they are allowed here."""
        readable: list[ReadableBoard] = []
        for board in boards:
            channel = reader.guild.get_channel(board.channel_id)
            if not isinstance(channel, discord.TextChannel) or (channel.is_nsfw() and not allow_nsfw):
                continue
            permissions = channel.permissions_for(reader)
            if permissions.view_channel and permissions.read_message_history:
                readable.append(cls(board, channel))
        return tuple(readable)


@dataclass(frozen=True, slots=True)
class Starred:
    """A listed post with its source message, or None if that cannot be shown."""

    post: StarredPost
    message: discord.Message | None

    @property
    def excerpt(self) -> str:
        """The start of the message on one line, or an empty string without text."""
        content = "" if self.message is None else " ".join(self.message.clean_content.split())
        return truncate_display_text(content, _SNIPPET_LENGTH)


class StarsScreen(Screen[None, Any, RedstoneSquid]):
    """List a board's posts by score. Only pass boards the reader can open."""

    policy = ResponseSpec(audience="personal", timeout=300, session=SessionSpec("stars"))

    board: ReadableBoard = ui.state(opaque=True)
    period: Period = ui.state(Period.ALL)
    drawn: Starred | None = ui.state(None, opaque=True)
    """The random post being shown instead of the list."""

    def __init__(self, client: RedstoneSquid, boards: Sequence[ReadableBoard]) -> None:
        self._client = client
        self._boards = {str(board.config.id): board for board in boards}
        self.board = boards[0]
        self.navigation = widgets.Navigation()
        self._browser = widgets.Browser[Starred, ComponentsV2Target, Request](
            PageSource(self._page),
            key="stars",
            identity=lambda item: str(item.post.origin_message_id),
            label=_label,
            summary=self._row,
            detail=self._detail,
            pagination=ui.pages.auto(size=_PAGE_SIZE),
            empty=tr(t"stars-empty = No messages here yet. React to a good one to help it get here."),
        )

    async def _page(self, selector: PageSelector, page_size: int) -> Page[Starred]:
        board = self.board
        page = await self._client.current_application().starboards.top_posts(
            board.config.id, since=self.period.since, selector=selector, page_size=page_size
        )
        read = [partial(self._read, board, post) for post in page.items]
        return page.with_items(tuple(await run_all(read, limit=DISCORD_FANOUT_LIMIT)))

    async def _read(self, board: ReadableBoard, post: StarredPost) -> Starred:
        try:
            message = (await self._client.lookup_message(post.channel_id, post.origin_message_id)).message
        except discord.HTTPException:
            message = None
        # The channel may have become private after the post was made.
        if message is not None and hidden_from_readers(message.channel, board.channel, board.config.sources or ()):
            message = None
        return Starred(post, message)

    @override
    def render(self) -> ScreenFrame:
        ui.provide(widgets.navigation.current, self.navigation)
        listing = self.drawn is None and self._browser.opened is None
        return ScreenFrame(
            title=tr(t"stars-title = Top starred messages")
            if self.drawn is None
            else tr(t"stars-random-title = Random starred message"),
            body=(
                listing
                and len(self._boards) > 1
                and ui.choices(
                    *(ui.choice(board.config.name, key=key) for key, board in self._boards.items()),
                    key="board",
                    selection=(str(self.board.config.id),),
                    on_change=self._choose_board,
                ),
                listing
                and ui.choices(
                    *(ui.choice(label, key=period) for period, label in _PERIOD_LABELS.items()),
                    key="period",
                    selection=(self.period,),
                    on_change=self._choose_period,
                ),
                self._browser if self.drawn is None else ui.stack(*self._detail(self.drawn)),
            ),
            actions=(
                ui.action(
                    tr(t"stars-random = Random") if self.drawn is None else tr(t"stars-another = Another one"),
                    self._draw,
                    key="random",
                ),
            ),
        )

    def _row(self, item: Starred) -> ui.TextLike:
        post, emoji = item.post, emoji_text(self.board.config.display_emoji)
        facts = Text.join(
            " · ",
            (
                md(t"**{emoji} {post.score:g}**"),
                mention(post.author_id),
                mention(post.channel_id, kind="channel"),
                timestamp_text(post.written_at.to_stdlib(), style="R"),
            ),
        )
        return Text.join("\n", (facts, ui.subtext(item.excerpt))) if item.excerpt else facts

    def _detail(self, item: Starred) -> tuple[_Node, ...]:
        config, post = self.board.config, item.post
        body = (
            ui.status(tr(t"stars-unavailable = I can't show this message here, but its starboard post is still up."))
            if item.message is None
            else starred_message(config, item.message, score=post.score, raw_count=post.raw_count)
        )
        url = f"https://discord.com/channels/{config.guild_id}/{config.channel_id}/{post.post_message_id}"
        return body, ui.action_row(ui.link(tr(t"stars-open-post = Starboard post"), url, key="starboard-post"))

    async def _choose_board(self, event: ui.ChoiceEvent) -> None:
        self.board = self._boards[event.selected[0]]
        self._browser.session.reset(PageSource(self._page))

    async def _choose_period(self, event: ui.ChoiceEvent) -> None:
        self.period = Period(event.selected[0])
        self._browser.session.reset(PageSource(self._page))

    async def _draw(self, event: ui.PressEvent) -> None:
        board = self.board
        post = await self._client.current_application().starboards.random_post(board.config.id, since=self.period.since)
        if post is None:
            await event.notice(tr(t"stars-nothing-to-draw = There are no messages to pick from yet."))
            return
        self.drawn = await self._read(board, post)
        self.navigation.enter(self, scope=(), is_open=lambda: self.drawn is not None, close=self._close_drawn)

    def _close_drawn(self) -> None:
        self.drawn = None


def _label(item: Starred) -> ui.TextLike:
    if item.message is None:
        return tr(t"stars-hidden-message = Message that can't be shown")
    author = item.message.author.display_name
    return truncate_display_text(f"{author}: {item.excerpt}" if item.excerpt else author, 100)
