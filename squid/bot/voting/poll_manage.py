"""Correct or end a poll after posting it."""

from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import TYPE_CHECKING, Any, Self, cast, override

import discord

import squid_ui as ui
from squid.bot.accounts.identity import ensure_account
from squid.bot.frame import Confirmation, ScreenFrame
from squid.bot.routes import AppRequest, AppRoutes, ScreenUnavailable
from squid.bot.ui import tr, user_markdown_paragraph
from squid.bot.voting.actors import describe_rejection, resolve_actor
from squid.bot.voting.poll_composer import DESCRIPTION_FIELD, POLL_DURATION
from squid.bot.voting.poll_display import CARD_SHORTENED, CARD_TOO_LONG, CardFit, poll_deadline
from squid.core.actors import UserActor
from squid.core.voting.application import VoteService
from squid.core.voting.application.services import FinalRecount
from squid.core.voting.domain import CastVoteResult, VoteRejection, VoteSessionSnapshot
from squid_i18n import Text
from squid_ui.ext.discord import Request, ResponseSpec, ScopeKind, Screen, SessionSpec

if TYPE_CHECKING:
    from squid.bot.app import RedstoneSquid
    from squid.bot.voting.cog import VoteCog

router = AppRoutes()

_NEW_DURATION = ui.forms.DurationField(
    key="duration",
    label=tr(t"poll-manage-duration = Close in"),
    description=tr(
        t"poll-manage-duration-help = Like 30m, 2h15m or 2 days from now. Leave empty to keep the closing time."
    ),
    minimum=POLL_DURATION.minimum,
    maximum=POLL_DURATION.maximum,
    chrome=POLL_DURATION.chrome,
    required=False,
)


class PollManageScreen(Screen[None]):
    """An open poll's author or staff rewording it, moving its closing time, or ending it."""

    policy = ResponseSpec(
        audience="personal", timeout=600, session=SessionSpec("poll-manage", scope=ScopeKind.USER_GUILD)
    )

    snapshot: VoteSessionSnapshot = ui.state()
    ended: Text | None = ui.state(None)
    """How this screen ended the poll."""

    def __init__(
        self,
        client: RedstoneSquid,
        actor: Callable[[], Awaitable[UserActor]],
        snapshot: VoteSessionSnapshot,
        *,
        recount: FinalRecount,
    ) -> None:
        self._client = client
        self._resolve_actor = actor
        self._recount = recount
        self.snapshot = snapshot
        self.confirmation = Confirmation()

    @router.route("/polls/{poll_id}/manage")
    @classmethod
    async def open(cls, request: AppRequest, poll_id: int) -> Self:
        """Open an open poll for its author or for staff who may close it."""
        bot, member = request.client, request.user
        application = bot.current_application()
        snapshot = await application.votes.get_session(poll_id)
        if snapshot is None or not snapshot.is_open:
            raise ScreenUnavailable(
                describe_rejection(VoteRejection.NOT_FOUND if snapshot is None else VoteRejection.CLOSED)
            )
        if not isinstance(member, discord.Member):
            raise ScreenUnavailable(describe_rejection(VoteRejection.WRONG_GUILD))
        account_id = await bot.account_ids.resolve(lambda: application.accounts, member.id)
        rejection = snapshot.can_close(await resolve_actor(bot, member, account_id=account_id))
        if rejection is not None:
            raise ScreenUnavailable(describe_rejection(rejection))
        # Changes are recorded under an account.
        account = account_id if account_id is not None else await ensure_account(request)

        async def actor() -> UserActor:
            return await resolve_actor(bot, member.guild.get_member(member.id) or member, account_id=account)

        return cls(bot, actor, snapshot, recount=cast("VoteCog", bot.get_cog("VoteCog")).reactions.count_cards)

    @override
    def render(self) -> ScreenFrame:
        poll = self.snapshot.poll
        assert poll is not None
        question = ui.paragraph(ui.md(t"**{poll.question}**"))
        title = tr(t"poll-manage-title = Manage poll")
        if self.ended is not None or not self.snapshot.is_open:
            return ScreenFrame(
                title=title, body=(question, ui.status(self.ended or describe_rejection(VoteRejection.CLOSED)))
            )
        edit = ui.form_trigger(
            tr(t"poll-manage-edit = Edit"),
            ui.forms.FormSpec[Request[Any, Any]](
                tr(t"poll-manage-edit-title = Edit poll"),
                (
                    ui.forms.TextAreaField(
                        key="question",
                        label=tr(t"bot-voting-poll-wizard-question = Question"),
                        description=tr(
                            t"poll-manage-question-help = The poll will say it was edited. Choices can't change."
                        ),
                        maximum=300,
                    ),
                    DESCRIPTION_FIELD,
                    _NEW_DURATION,
                ),
                prefill={"question": poll.question, "description": poll.description},
            ),
            key="edit",
            on_submit=self._edit,
        )
        return ScreenFrame(
            title=title,
            body=(
                question,
                bool(poll.description) and user_markdown_paragraph(poll.description),
                poll_deadline(poll.deadline),
                CardFit.of(self.snapshot) is not CardFit.WHOLE and ui.status(CARD_SHORTENED, tone=ui.Tone.WARNING),
            ),
            interrupt=self.confirmation.pending,
            actions=(
                edit,
                ui.action(tr(t"poll-manage-close = Close now"), self._ask_close, key="close"),
                ui.action(tr(t"poll-review-void = Cancel poll"), self._ask_cancel, key="cancel", tone=ui.Tone.DANGER),
            ),
        )

    async def _edit(self, event: ui.SubmitEvent[Request]) -> None:
        assert self.snapshot.poll is not None
        question = cast(str, event.values["question"])
        description = cast("str | None", event.values.get("description")) or ""
        edited = replace(self.snapshot.poll, question=question, description=description)
        if CardFit.of(replace(self.snapshot, poll=edited)) is CardFit.TOO_LONG:
            await event.notice(CARD_TOO_LONG)
            return
        await self._apply(
            event,
            await (await self._votes()).edit_poll(
                self.snapshot,
                question=question,
                description=description,
                duration_seconds=cast("int | None", event.values.get("duration")),
            ),
        )

    async def _ask_close(self, event: ui.ActionEvent[Request]) -> None:
        self._ask(
            tr(t"poll-close-question = Close this poll early?"),
            confirm=tr(t"bot-voting-controls-close-poll = Close poll"),
            note=tr(t"poll-close-consequence = Its result is announced right away. This cannot be undone."),
            on_confirm=self._close,
        )

    async def _ask_cancel(self, event: ui.ActionEvent[Request]) -> None:
        self._ask(
            tr(t"poll-cancel-question = Cancel this poll?"),
            confirm=tr(t"poll-review-void = Cancel poll"),
            note=tr(t"poll-review-void-help = It ends without a result. This cannot be undone."),
            on_confirm=self._cancel,
        )

    def _ask(
        self, title: Text, *, confirm: Text, note: Text, on_confirm: Callable[[ui.ActionEvent[Any]], Awaitable[None]]
    ) -> None:
        assert self.snapshot.poll is not None
        self.confirmation.ask(
            title,
            ui.plain(self.snapshot.poll.question),
            confirm=confirm,
            cancel=tr(t"poll-manage-keep = Keep voting open"),
            note=note,
            on_confirm=on_confirm,
        )

    async def _close(self, event: ui.ActionEvent[Any]) -> None:
        # Counts reactions added while the bot was offline before the result is fixed.
        result = await (await self._votes()).close(self.snapshot.id, recount=self._recount)
        await self._apply(
            event,
            result,
            tr(t"bot-voting-controls-poll-closed = Poll closed.")
            if result.just_closed
            else tr(
                t"poll-final-count-pending = Voting has ended. The result will appear on the poll once the last votes are counted."
            ),
        )

    async def _cancel(self, event: ui.ActionEvent[Any]) -> None:
        await self._apply(
            event,
            await (await self._votes()).cancel_poll(self.snapshot),
            tr(t"poll-manage-cancelled = Poll cancelled. It has no result."),
        )

    async def _votes(self) -> VoteService:
        """Voting as the caller with their current roles."""
        return self._client.application_for(await self._resolve_actor()).votes

    async def _apply(
        self, event: ui.interactions.ActionResponder, result: CastVoteResult, ended: Text | None = None
    ) -> None:
        """Show the changed poll here and on its cards, or what the poll is now if the change was refused."""
        if result.rejection is None and result.session is not None:
            self.snapshot = result.session
            self.ended = ended
            await self._client.refresh_posts("vote_session", str(result.session.id))
            return
        current = await self._client.current_application().votes.get_session(self.snapshot.id)
        self.snapshot = current or self.snapshot
        if self.snapshot.is_open:
            await event.notice(
                describe_rejection(VoteRejection.NOT_AUTHORIZED)
                if result.rejection is VoteRejection.NOT_AUTHORIZED
                else tr(t"poll-manage-changed = Someone else changed this poll. Check it and try again.")
            )
