"""Mirror case conversations into the staff forum, and take replies from Discord.

Each conversation gets one post in the owner guild's case forum and one message per entry.
A message typed in a post becomes a staff note, and follows edits and deletion of that message. Replies to the submitter go through the Reply
form, from the post for staff and from their DM for authors, so a note never reaches an author
by accident. The staff role follows who may discuss cases.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any, override
from uuid import UUID

import discord
from discord.ext.commands import Cog
from whenever import Instant, TimeDelta

import squid_ui as ui
from squid.bot.catalogue.build_label import build_reference
from squid.bot.errors import render_request_error
from squid.bot.routes import AppRequest, AppRoutes
from squid.bot.ui import text_node, truncate_display_text
from squid.core.actors import ActingContext
from squid.core.conversations.application import CaseForum
from squid.core.conversations.domain import (
    Awaiting,
    Case,
    EntryKind,
    EventKind,
    ForumItem,
    ForumMessage,
    TimelineEntry,
)
from squid.core.conversations.reasons import REASONS
from squid.core.errors import DomainError, NotFoundError
from squid.core.i18n import DEFAULT_LOCALE, localization_for, tr
from squid.core.settings.domain.runtime import RuntimeSettings
from squid.runtime import BotApplication, JobHandle
from squid_i18n import Text, discord_markup, discord_text, md_tr
from squid_ui.ext.discord import request as discord_request

if TYPE_CHECKING:
    import squid.bot.app

logger = logging.getLogger(__name__)
router = AppRoutes()

_BATCH = 20
_BACKLOG = TimeDelta(hours=24 * 7)
"""How far back the forum catches up, so enabling it does not replay every old case."""
_UNCONFIRMED = TimeDelta(minutes=2)
_SWEEP = TimeDelta(minutes=5)
_EXCERPT = 1500
"""Characters of a message a forum post quotes, leaving room for escaping and the heading."""

type CaseOpening = Callable[[CaseForum], Awaitable[tuple[Case, int, int | None]]]
"""Finds a case and its conversation for staff, as `CaseForum.open` or `CaseForum.open_build` do."""


def _plain(text: Text) -> str:
    return discord_text(text.document(localization_for(DEFAULT_LOCALE)), escape=discord.utils.escape_markdown)


def _author(entry: TimelineEntry) -> Text:
    if entry.author is not None and entry.author.name:
        return Text(entry.author.name)
    if entry.from_staff:
        return tr(t"case-forum-staff = Staff")
    return tr(t"case-forum-squid = Squid") if entry.author is None else tr(t"case-forum-someone = Someone")


def render_entry(entry: TimelineEntry) -> str:
    """One entry as staff read it in the forum: who did what, its reasons, then the message."""
    author = _author(entry)
    match entry.event:
        case EventKind.APPROVED:
            heading = md_tr(t"case-forum-approved = **{author}** approved the submission")
        case EventKind.REJECTED:
            heading = md_tr(t"case-forum-rejected = **{author}** rejected the submission")
        case EventKind.CHANGES_REQUESTED:
            heading = md_tr(t"case-forum-changes = **{author}** asked for changes")
        case EventKind.RESUBMITTED:
            heading = tr(t"case-forum-resubmitted = The build was edited and is back in review")
        case EventKind.EDITED:
            heading = md_tr(t"case-forum-edited = **{author}** edited the submission")
        case EventKind.REOPENED:
            heading = md_tr(t"case-forum-reopened = **{author}** reopened the review")
        case None if entry.kind is EntryKind.NOTE:
            heading = md_tr(t"case-forum-note = **{author}** left a note")
        case None if entry.from_staff and entry.signed_as_staff:
            heading = md_tr(t"case-forum-reply-signed = **{author}** replied to the submitter, signed as Staff")
        case None if entry.from_staff:
            heading = md_tr(t"case-forum-reply = **{author}** replied to the submitter")
        case None:
            heading = md_tr(t"case-forum-wrote = **{author}** wrote to staff")
    lines = [heading]
    if titles := [REASONS[choice.code].title for choice in entry.reasons if choice.code in REASONS]:
        reasons = Text.join(", ", titles)
        lines.append(md_tr(t"case-forum-reasons = **Reasons:** {reasons}"))
    body = truncate_display_text(entry.body or "", _EXCERPT)
    lines.extend(discord_markup("> ") + line for line in body.splitlines() if line.strip())
    return _plain(Text.join("\n", lines))


_TAGS = {
    Awaiting.STAFF: tr(t"case-forum-tag-staff = Waiting on staff"),
    Awaiting.AUTHOR: tr(t"case-forum-tag-author = Waiting on author"),
    None: tr(t"case-forum-tag-decided = Decided"),
}


def _reply_view(submission_id: UUID, *, staff: bool) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    route = staff_reply if staff else reply
    label = tr(t"case-reply-to-submitter = Reply to submitter") if staff else tr(t"case-reply = Reply")
    view.add_item(discord.ui.Button(label=_plain(label), custom_id=route.bind(submission_id=submission_id).route_id))
    return view


class CaseCog(Cog):
    """Keep the case forum, its tags and the staff role in step with core."""

    def __init__(self, bot: squid.bot.app.RedstoneSquid) -> None:
        self.bot = bot
        self._jobs: list[JobHandle] = []
        # One sender at a time, so a post is never opened twice by this process.
        self._lock = asyncio.Lock()
        self._synced: tuple[int, Instant] | None = None
        """The permission epoch the staff role last matched, and when."""

    @override
    async def cog_load(self) -> None:
        tasks = self.bot.background_tasks
        self._jobs = [
            tasks.start_periodic(self.sync_forum, name="case-forum", interval=10),
            tasks.start_periodic(self.sync_staff_role, name="case-staff-role", interval=30),
        ]

    @override
    async def cog_unload(self) -> None:
        for job in self._jobs:
            await self.bot.background_tasks.cancel(job)

    async def _forum(self, settings: RuntimeSettings) -> discord.ForumChannel | None:
        if not settings.case_forum_channel_ids:
            return None
        channel = self.bot.get_channel(settings.case_forum_channel_ids[0])
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(settings.case_forum_channel_ids[0])
            except discord.HTTPException:
                logger.warning("The case forum channel cannot be fetched")
                return None
        if not isinstance(channel, discord.ForumChannel):
            logger.warning("The case forum setting does not name a forum channel")
            return None
        return channel

    async def sync_forum(self, context: ActingContext) -> None:
        """Post every new entry in its case's forum post, opening the post first if needed."""
        await self.bot.wait_until_ready()
        application = self.bot.open(context)
        forum = await self._forum(await application.settings.get_runtime())
        if forum is None:
            return
        async with self._lock:
            now = Instant.now()
            await application.case_forum.retry_unsent(older_than=now - _UNCONFIRMED, limit=_BATCH)
            # Items list the post as it was when read, so remember the posts this pass opens.
            opened: dict[int, int] = {}
            for item in await application.case_forum.pending(since=now - _BACKLOG, limit=_BATCH):
                try:
                    thread_id = opened.get(item.conversation_id, item.thread_id)
                    opened[item.conversation_id] = await self._deliver(application, forum, item, thread_id)
                except discord.HTTPException:
                    # The claim stays unconfirmed, so a later pass sends it again.
                    logger.exception("Could not post a case entry", extra={"squid.entry_id": item.entry.id})

    async def _deliver(
        self, application: BotApplication, forum: discord.ForumChannel, item: ForumItem, thread_id: int | None
    ) -> int:
        """Post one entry and return its post's thread ID."""
        thread = await self._thread(application, forum, item.case, item.conversation_id, thread_id)
        if not await application.case_forum.claim(item.entry.id, thread.id):
            return thread.id
        if thread.archived:
            await thread.edit(archived=False)
        message = await thread.send(
            render_entry(item.entry),
            allowed_mentions=discord.AllowedMentions.none(),
            # The entry's ID repeats on a retry, so Discord can drop the duplicate.
            nonce=item.entry.id,
        )
        await application.case_forum.delivered(item.entry.id, message.id)
        await self._tag(forum, thread, item.awaiting)
        return thread.id

    async def open_post(self, staff: BotApplication, opening: CaseOpening) -> tuple[Case, discord.Thread] | None:
        """The case `opening` finds and its forum post, opened now if it has none; None when the
        forum is not set.

        Raises:
            NotFoundError: `staff` may not discuss the submission.
        """
        forum = await self._forum(await staff.settings.get_runtime())
        if forum is None:
            return None
        case, conversation_id, thread_id = await opening(staff.case_forum)
        async with self._lock:
            worker = self.bot.open(ActingContext.worker("case-forum"))
            return case, await self._thread(worker, forum, case, conversation_id, thread_id)

    async def _thread(
        self,
        application: BotApplication,
        forum: discord.ForumChannel,
        case: Case,
        conversation_id: int,
        thread_id: int | None,
    ) -> discord.Thread:
        """The conversation's post, opening it with the case's build, link and Reply button if it
        has none or its post was deleted.

        `application` acts as the case forum worker.
        """
        if thread_id is not None:
            try:
                existing = self.bot.get_channel(thread_id) or await self.bot.fetch_channel(thread_id)
            except discord.NotFound:
                await application.case_forum.detach(thread_id)
            else:
                if isinstance(existing, discord.Thread):
                    return existing
        build = await application.build_queries.get(case.build_id)
        name = _plain(build_reference(build)) if build is not None else str(case.build_id)
        lines = [
            _plain(
                tr(t"case-forum-intro = Messages typed here are notes for staff. Use Reply to write to the submitter.")
            )
        ]
        if site := self.bot.notification_site_url:
            lines.append(f"{site.rstrip('/')}/submissions/{case.submission_id}")
        created = await forum.create_thread(
            name=truncate_display_text(f"#{case.build_id} {name}", 100),
            content="\n".join(lines),
            view=_reply_view(case.submission_id, staff=True),
            allowed_mentions=discord.AllowedMentions.none(),
        )
        recorded = await application.case_forum.attach(conversation_id, created.thread.id)
        if recorded != created.thread.id:
            # Another sender opened a post first; keep theirs.
            await created.thread.delete()
            other = self.bot.get_channel(recorded) or await self.bot.fetch_channel(recorded)
            assert isinstance(other, discord.Thread)
            return other
        return created.thread

    async def _tag(self, forum: discord.ForumChannel, thread: discord.Thread, awaiting: Awaiting | None) -> None:
        name = _plain(_TAGS[awaiting])
        tag = discord.utils.get(forum.available_tags, name=name)
        try:
            if tag is None:
                tag = await forum.create_tag(name=name)
            others = [
                applied for applied in thread.applied_tags if applied.name not in {_plain(t) for t in _TAGS.values()}
            ]
            if tag not in thread.applied_tags:
                await thread.edit(applied_tags=[*others, tag][:5])
        except discord.Forbidden:
            logger.warning("The bot cannot manage the case forum's tags")

    @Cog.listener(name="on_message")
    async def take_note(self, message: discord.Message) -> None:
        """Record a message a staff member typed in a case post as a staff note."""
        channel = message.channel
        if message.author.bot or not isinstance(channel, discord.Thread) or not message.content.strip():
            return
        if message.type not in (discord.MessageType.default, discord.MessageType.reply):
            return
        if not await self._in_forum(channel):
            return
        submission_id = await self.bot.current_application().case_forum.submission_for_thread(channel.id)
        if submission_id is None or not isinstance(message.author, discord.Member):
            return
        actor = await self.bot.actors.resolve(message.author)
        try:
            await self.bot.application_for(actor).conversations.post(
                submission_id, EntryKind.NOTE, message.content, forum_message=ForumMessage(channel.id, message.id)
            )
        except DomainError:
            # Someone who cannot discuss cases sees the forum: keep the message out of the record.
            await message.add_reaction("\N{CROSS MARK}")

    @Cog.listener(name="on_raw_message_edit")
    async def rewrite_note(self, payload: discord.RawMessageUpdateEvent) -> None:
        """Change a note when its author edits the message it was typed as."""
        message = payload.message
        if message.author.bot or not message.content.strip() or not await self._in_forum(message.channel):
            return
        actor = await self.bot.actors.resolve(message.author)
        try:
            await self.bot.application_for(actor).case_forum.rewrite_note(message.id, message.content)
        except DomainError:
            await message.add_reaction("\N{CROSS MARK}")

    @Cog.listener(name="on_raw_message_delete")
    async def delete_note(self, payload: discord.RawMessageDeleteEvent) -> None:
        if await self._in_forum(self.bot.get_channel(payload.channel_id)):
            await self.bot.open(ActingContext.worker("case-forum")).case_forum.delete_notes([payload.message_id])

    @Cog.listener(name="on_raw_bulk_message_delete")
    async def delete_notes(self, payload: discord.RawBulkMessageDeleteEvent) -> None:
        if await self._in_forum(self.bot.get_channel(payload.channel_id)):
            await self.bot.open(ActingContext.worker("case-forum")).case_forum.delete_notes(list(payload.message_ids))

    async def _in_forum(self, channel: object) -> bool:
        """Whether `channel` is a post in the case forum."""
        if not isinstance(channel, discord.Thread):
            return False
        settings = await self.bot.recent_runtime_settings()
        return channel.parent_id in settings.case_forum_channel_ids

    async def _owners(self) -> set[int]:
        """The Discord IDs of the bot's owners, who hold the staff role without a grant."""
        info = await self.bot.application_info()
        return {member.id for member in info.team.members} if info.team else {info.owner.id}

    async def staff_outside(self) -> list[discord.User | int]:
        """Staff who cannot see the case forum because they are not in the owner guild, by
        name where Discord knows them. Empty when there is no owner guild."""
        guild = None if self.bot.owner_server_id is None else self.bot.get_guild(self.bot.owner_server_id)
        if guild is None:
            return []
        _, staff = await self.bot.open(ActingContext.worker("case-forum")).case_forum.staff()
        members = await self.bot.members.resolve(guild, staff | await self._owners())
        outside: list[discord.User | int] = []
        for discord_id in sorted(discord_id for discord_id, member in members.items() if member is None):
            try:
                outside.append(await self.bot.fetch_user(discord_id))
            except discord.HTTPException:
                outside.append(discord_id)
        return outside

    async def sync_staff_role(self, context: ActingContext) -> None:
        """Give the staff role to everyone who may discuss cases, and take it back when they no longer may.

        Without member events the bot cannot list who holds a role, so it leaves alone anyone
        else who was given it by hand.
        """
        await self.bot.wait_until_ready()
        application = self.bot.open(context)
        settings = await application.settings.get_runtime()
        owner_guild = self.bot.owner_server_id
        guild = None if owner_guild is None else self.bot.get_guild(owner_guild)
        if not settings.case_staff_role_ids or guild is None:
            return
        role = guild.get_role(settings.case_staff_role_ids[0])
        if role is None:
            logger.warning("The case staff role is not in the owner guild")
            return
        # A permission change moves the epoch; a grant that expires does not, so sweep anyway.
        now = Instant.now()
        epoch, staff = await application.case_forum.staff()
        if self._synced is not None and self._synced[0] == epoch and now - self._synced[1] < _SWEEP:
            return
        staff |= await self._owners()
        reason = _plain(tr(t"case-staff-role-reason = Follows who may discuss cases"))
        held = await application.case_forum.role_holders(role.id)
        members = await self.bot.members.resolve(guild, staff | held)
        for discord_id, member in members.items():
            keep = discord_id in staff and member is not None
            if keep and discord_id not in held:
                await application.case_forum.set_role_holder(role.id, discord_id, holds=True)
            if member is not None and keep != (role in member.roles):
                try:
                    await (member.add_roles if keep else member.remove_roles)(role, reason=reason)
                except discord.HTTPException:
                    # Usually a member who left or outranks the bot, so leave it to the next sweep.
                    logger.warning("Could not change a member's case staff role", exc_info=True)
                    continue
            if not keep and discord_id in held:
                await application.case_forum.set_role_holder(role.id, discord_id, holds=False)
        if members.keys() != staff | held:
            # Discord could not look everyone up, so do not wait for the next sweep.
            return
        self._synced = epoch, now


class ReplyForm(ui.forms.Form[Any]):
    title = tr(t"case-reply-title = Reply")
    body = ui.forms.TextAreaField(label=tr(t"case-reply-body = Message"), maximum=2000)


class StaffReplyForm(ReplyForm):
    title = tr(t"case-reply-staff-title = Reply to the submitter")
    signed = ui.forms.ChoiceField(
        label=tr(t"case-reply-sign = Sign as"),
        options=(
            ui.forms.ChoiceOption("name", tr(t"case-reply-sign-name = My name"), value=False),
            ui.forms.ChoiceOption(
                "staff", tr(t"case-reply-sign-staff = Staff, hiding my name from the submitter"), value=True
            ),
        ),
    )

    def __init__(self) -> None:
        super().__init__(signed=False)


async def _send_reply(submission_id: UUID, interaction: discord.Interaction[Any], form: ReplyForm) -> None:
    request = await discord_request(interaction)
    bot = request.client
    try:
        actor = await bot.actors.resolve(request, refresh=True)
        signed = isinstance(form, StaffReplyForm) and form.signed
        await bot.application_for(actor).conversations.post(
            submission_id, EntryKind.MESSAGE, form.body, signed_as_staff=signed
        )
    except DomainError as error:
        await request.respond(render_request_error(request, error), audience="personal")
        return
    await request.respond(text_node(tr(t"case-reply-sent = Sent.")), audience="personal")


async def _invalid(interaction: discord.Interaction[Any], _result: object) -> None:
    request = await discord_request(interaction)
    await request.respond(
        text_node(tr(t"case-reply-invalid = Write a message of up to 2000 characters.")), audience="personal"
    )


# The form must be Discord's first response, so these open it before reading anything.
@router.route("/cases/{submission_id}/reply")
async def reply(request: AppRequest, submission_id: UUID) -> None:
    """Write to staff, or as a staff member who also maintains the build, from a DM."""
    form = ReplyForm()
    await request.form(form, on_submit=lambda i, f: _send_reply(submission_id, i, f), on_invalid=_invalid)


@router.route("/cases/{submission_id}/staff-reply")
async def staff_reply(request: AppRequest, submission_id: UUID) -> None:
    """Write to the submitter from the case forum, signed by name or as Staff."""
    form = StaffReplyForm()
    await request.form(form, on_submit=lambda i, f: _send_reply(submission_id, i, f), on_invalid=_invalid)


@router.route("/builds/{build_id}/discuss")
async def discuss(request: AppRequest, build_id: int) -> None:
    """Open the forum post of a new build's case for staff, creating it if the case has none yet."""
    await _discuss(request, lambda forum: forum.open_build(build_id))


@router.route("/cases/{submission_id}/discuss")
async def discuss_submission(request: AppRequest, submission_id: UUID) -> None:
    """Open a submission's forum post for staff, as `discuss` does, from a public vote card."""
    await _discuss(request, lambda forum: forum.open(submission_id))


async def _discuss(request: AppRequest, opening: CaseOpening) -> None:
    bot = request.client
    actor = await bot.actors.resolve(request, refresh=True)
    cog = bot.get_cog(CaseCog.__name__)
    assert isinstance(cog, CaseCog)
    try:
        opened = await cog.open_post(bot.application_for(actor), opening)
    except NotFoundError:
        # Public vote cards show Discuss to everyone.
        message = tr(
            t"case-forum-staff-only = Only staff discuss cases here. Maintainers can reply from their case messages or the website."
        )
        await request.respond(text_node(message), audience="personal")
        return
    if opened is None:
        await request.respond(text_node(tr(t"case-forum-off = The case forum is not set up.")), audience="personal")
        return
    case, thread = opened
    site = bot.notification_site_url
    if site and (await bot.members.resolve(thread.guild, (request.user.id,))).get(request.user.id) is None:
        # The forum is only visible in the home server; elsewhere the website shows the case.
        link = f"{site.rstrip('/')}/submissions/{case.submission_id}"
        await request.respond(
            text_node(
                md_tr(t"case-forum-outside = You are not in the home server, so discuss it on the website: {link}")
            ),
            audience="personal",
        )
        return
    link = thread.jump_url
    await request.respond(text_node(md_tr(t"case-forum-open = Discuss it in {link}")), audience="personal")


async def setup(bot: squid.bot.app.RedstoneSquid) -> None:
    await bot.add_cog(CaseCog(bot))
    bot.ui_router.mount(__name__, reply, staff_reply, discuss, discuss_submission)


async def teardown(bot: squid.bot.app.RedstoneSquid) -> None:
    bot.ui_router.unmount(__name__)
